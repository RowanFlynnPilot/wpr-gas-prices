#!/usr/bin/env python3
"""
WPR Gas Price Scraper — GasBuddy GraphQL + EIA Edition
=======================================================
Fetches all fuel types from GasBuddy for Wisconsin cities via their
GraphQL API using curl_cffi (Chrome impersonation — no proxy needed),
plus EIA weekly trend data.
Fully automated via GitHub Actions.
"""

import argparse
import json
import logging
import os
import re
import statistics
import sys
import time
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import requests

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

CITIES = {
    # Central / northern Wisconsin — WPR's core readership area
    "Wausau":           "Wausau, WI",
    "Stevens Point":    "Stevens Point, WI",
    "Wisconsin Rapids": "Wisconsin Rapids, WI",
    "Marshfield":       "Marshfield, WI",
    "Rhinelander":      "Rhinelander, WI",
    "Merrill":          "Merrill, WI",
    "Mosinee":          "Mosinee, WI",
    "Antigo":           "Antigo, WI",
    # Added 2026-12-11 (see LOCAL_ONLY_CITIES): listed and mapped, not averaged
    "Weston":           "Weston, WI",
    "Tomahawk":         "Tomahawk, WI",
    "Medford":          "Medford, WI",
    "Minocqua":         "Minocqua, WI",
    "Shawano":          "Shawano, WI",
    "Waupaca":          "Waupaca, WI",
    # Other major Wisconsin metros
    "Eau Claire":  "Eau Claire, WI",
    "Green Bay":   "Green Bay, WI",
    "Appleton":    "Appleton, WI",
    "Madison":     "Madison, WI",
    "Milwaukee":   "Milwaukee, WI",
    "La Crosse":   "La Crosse, WI",
    "Fond du Lac": "Fond du Lac, WI",
    "Janesville":  "Janesville, WI",
    "Kenosha":     "Kenosha, WI",
    "Oshkosh":     "Oshkosh, WI",
    "Racine":      "Racine, WI",
    "Sheboygan":   "Sheboygan, WI",
    "Superior":    "Superior, WI",
    "Waukesha":    "Waukesha, WI",
}

# City centers (lat, lng). Passed with each search so GasBuddy returns the 20
# stations NEAREST the center. Without them a city search returned the 20
# cheapest stations in a wide area: on 2026-11-21 none of the eight "cheapest in
# Wausau" stations was in Wausau (Abbotsford, Colby, Spencer, Marshfield...), and
# 74 of 172 listed stations statewide sat outside the city they were filed under.
# Must match CITY_COORDS in docs/widget-logic.js (test_city_centers_match_the_map).
CITY_CENTERS = {
    "Wausau": (44.959, -89.630), "Stevens Point": (44.524, -89.574),
    "Wisconsin Rapids": (44.384, -89.817), "Marshfield": (44.669, -90.172),
    "Rhinelander": (45.637, -89.412), "Merrill": (45.180, -89.683),
    "Mosinee": (44.793, -89.703), "Antigo": (45.140, -89.152),
    "Weston": (44.891, -89.548), "Tomahawk": (45.471, -89.730),
    "Medford": (45.139, -90.340), "Minocqua": (45.871, -89.711),
    "Shawano": (44.782, -88.609), "Waupaca": (44.358, -89.086),
    "Eau Claire": (44.811, -91.498), "Green Bay": (44.519, -88.020),
    "Appleton": (44.262, -88.415), "Madison": (43.073, -89.401),
    "Milwaukee": (43.039, -87.906), "La Crosse": (43.801, -91.240),
    "Fond du Lac": (43.775, -88.439), "Janesville": (42.683, -89.019),
    "Kenosha": (42.585, -87.821), "Oshkosh": (44.025, -88.543),
    "Racine": (42.726, -87.783), "Sheboygan": (43.751, -87.714),
    "Superior": (46.721, -92.104), "Waukesha": (43.012, -88.232),
}

# Towns that are listed, mapped and get their own history, but stay OUT of the
# statewide average. The average is a station-count-weighted pool of the cities
# scraped, so adding six northern towns (about 80 stations, priced above the
# state figure) would have lifted it by roughly 3 cents overnight: a jump that
# never happened at the pump, in the series every trend claim is built on.
# Statewide low/high (station extremes, not a time series) do include them.
# Add future small towns here too; to change what the average covers, bump
# PRICE_METHOD so nothing compares across the change.
LOCAL_ONLY_CITIES = frozenset({"Weston", "Tomahawk", "Medford", "Minocqua", "Shawano", "Waupaca"})

# How metro prices are sampled. Recorded on gas_prices.json and on every history
# day, so comparisons never span a change of method (a jump that never happened
# at the pump). 1 = the 20 cheapest stations in GasBuddy's wide search area
# (until 2026-11-21); 2 = the 20 stations nearest the city center.
PRICE_METHOD = 2

# GasBuddy fuelProduct values → our internal keys
FUEL_MAP = {
    "regular_gas":  "regular",
    "midgrade_gas": "mid_grade",
    "premium_gas":  "premium",
    "diesel":       "diesel",
}

PRIORITY_METROS = ["Wausau", "Eau Claire", "Green Bay", "Appleton", "Madison", "Milwaukee"]

# Longest 429 wait we will sit through before giving up on the whole run. Short
# windows are worth waiting out; a multi-minute ban is not, and retrying into it
# only refreshes it (see retry_after_seconds).
RATE_LIMIT_MAX_WAIT = 120
DEFAULT_OUTPUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "gas_prices.json")

GASBUDDY_HOME    = "https://www.gasbuddy.com/home"
GASBUDDY_GRAPHQL = "https://www.gasbuddy.com/graphql"

# Entry pages tried when hunting for the CSRF token. Cloudflare's bot rules are
# per-route, so a block on /home doesn't always mean the site is unreachable.
GASBUDDY_ENTRY_URLS = [GASBUDDY_HOME, "https://www.gasbuddy.com/"]

# curl_cffi impersonation targets, rotated across CSRF attempts. Each presents a
# different TLS/JA3 + HTTP2 fingerprint; Cloudflare scores them independently, so
# rotating costs nothing and occasionally clears a block a single profile can't.
IMPERSONATE_PROFILES = ["chrome", "chrome131", "chrome124", "safari17_0"]

# GraphQL query: stations with prices + statewide trend data
LOCATION_QUERY = (
    "query LocationBySearchTerm("
    "$brandId: Int, $cursor: String, $fuel: Int, $lat: Float, "
    "$lng: Float, $maxAge: Int, $search: String) { "
    "locationBySearchTerm(lat: $lat, lng: $lng, search: $search) { "
    "stations(brandId: $brandId cursor: $cursor fuel: $fuel lat: $lat "
    "lng: $lng maxAge: $maxAge) { results { "
    "name address { line1 locality } "
    "prices { cash { price postedTime } credit { price postedTime } fuelProduct } } } "
    "trends { areaName country today todayLow trend } } }"
)

class _RedactingFormatter(logging.Formatter):
    """Strips API keys from every log line, tracebacks included.

    requests' exception text carries the full request URL, and the EIA key rides in
    its query string — so a failed EIA call logged with log.exception() used to
    print the key into the Actions log. Redacting at the formatter catches every
    path, not just the ones someone remembered to sanitise.
    """

    def format(self, record: logging.LogRecord) -> str:
        return re.sub(r"api_key=[^&\s\"']+", "api_key=***", super().format(record))


logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
for _handler in logging.getLogger().handlers:
    _handler.setFormatter(_RedactingFormatter("%(asctime)s [%(levelname)s] %(message)s"))
log = logging.getLogger(__name__)

CENTRAL = ZoneInfo("America/Chicago")


def central_date(now_utc: datetime | None = None) -> date:
    """Today's calendar date in Wisconsin.

    Every "as of" stamp and history key uses this, never the UTC date: the 03:00 UTC
    cron lands at 10pm Central and used to label the evening's data with
    *tomorrow's* date, so the widget read "as of September 26" on the 25th.
    `scraped_at` stays a UTC timestamp — it's an instant, not a day.
    """
    now = now_utc or datetime.now(timezone.utc)
    return now.astimezone(CENTRAL).date()


def central_date_key(now_utc: datetime | None = None) -> str:
    """central_date() as the 'mm/dd/yy' form the data files use."""
    return central_date(now_utc).strftime("%m/%d/%y")


def write_json(path: str, obj, *, indent: int | None = None) -> None:
    """Write JSON atomically: to a sibling temp file, then rename over the target.

    A crash or kill mid-write can therefore never leave a truncated, unparseable
    data file behind — which is the one way the daily history could be lost (see
    update_history). `indent=None` writes the compact form the history/EIA files
    use; the widget-facing gas_prices.json stays indented for diff readability.
    """
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        if indent is None:
            json.dump(obj, f, separators=(",", ":"), ensure_ascii=False)
        else:
            json.dump(obj, f, indent=indent, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    replace_file(tmp, path)


# On Windows another process (antivirus, the search indexer) can hold a file that
# was just written for a few milliseconds, and the rename fails with "Access is
# denied". It clears by itself: wait and try again before giving up.
REPLACE_RETRY_WAITS = (0.05, 0.2, 0.5, 1.0)


def replace_file(tmp: str, path: str) -> None:
    for wait in REPLACE_RETRY_WAITS:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)

# ---------------------------------------------------------------------------
# GasBuddy GraphQL helpers
# ---------------------------------------------------------------------------

def establish_session(attempts: int = 6):
    """Create a browser-impersonated session and obtain the CSRF token.

    GasBuddy sits behind Cloudflare, which 403s the GitHub Actions datacenter IP.
    Each attempt uses a **fresh session** with a rotated impersonation profile and
    entry URL, because Cloudflare scores TLS fingerprints and routes independently —
    the session that clears the wall carries the cookies the GraphQL calls need, so
    the winning session is the one we return.

    Rotation widens the odds but cannot defeat a pure IP-reputation block; when every
    attempt fails the caller aborts and the run is reported as a GasBuddy failure.

    Returns (session, token); token is "" if every attempt fails.
    """
    import curl_cffi.requests as cffi_req

    session = None
    for attempt in range(1, attempts + 1):
        profile = IMPERSONATE_PROFILES[(attempt - 1) % len(IMPERSONATE_PROFILES)]
        url     = GASBUDDY_ENTRY_URLS[(attempt - 1) % len(GASBUDDY_ENTRY_URLS)]
        session = cffi_req.Session(impersonate=profile)
        try:
            resp = session.get(url, timeout=20)
            resp.raise_for_status()
            match = re.search(r"window\.gbcsrf\s*=\s*[\"'](.*?)[\"']", resp.text)
            if match:
                log.info("CSRF token obtained (%.10s...) on attempt %d/%d [%s %s]",
                         match.group(1), attempt, attempts, profile, url)
                return session, match.group(1)
            log.warning("CSRF token not in HTML (attempt %d/%d) [%s %s]",
                        attempt, attempts, profile, url)
        except Exception as e:
            log.warning("CSRF fetch failed (attempt %d/%d) [%s %s]: %s",
                        attempt, attempts, profile, url, e)
        if attempt < attempts:
            wait = min(15 * attempt, 60)  # 15/30/45/60/60 — ride out transient blocks
            log.info("  retrying CSRF in %ds...", wait)
            time.sleep(wait)
    return session, ""


def make_graphql_headers(token: str) -> dict:
    return {
        "Content-Type": "application/json",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
        "apollo-require-preflight": "true",
        "Origin": "https://www.gasbuddy.com",
        "Referer": GASBUDDY_HOME,
        "gbcsrf": token,
    }


def parse_station_results(results: list) -> dict | None:
    """Aggregate GasBuddy station price nodes into avg/low/high/count per fuel.

    Pure function (no network) so it can be unit-tested against fixtures.
    Returns None if there are no stations or no usable regular-grade prices.
    """
    if not results:
        return None

    fuel_prices: dict[str, list[float]] = {}
    for station in results:
        for price_node in station.get("prices", []):
            fp = price_node.get("fuelProduct")
            fuel_key = FUEL_MAP.get(fp)
            if not fuel_key:
                continue
            raw = (price_node.get("credit") or price_node.get("cash") or {}).get("price")
            if raw is not None:
                try:
                    p = float(raw)
                    if 1.0 < p < 10.0:
                        fuel_prices.setdefault(fuel_key, []).append(p)
                except (ValueError, TypeError):
                    pass

    if not fuel_prices.get("regular"):
        return None

    city_data: dict = {"current_avg": {}, "low": {}, "high": {}, "station_count": {}}
    for fuel_key, prices in fuel_prices.items():
        city_data["current_avg"][fuel_key]   = round(statistics.mean(prices), 3)
        city_data["low"][fuel_key]           = round(min(prices), 3)
        city_data["high"][fuel_key]          = round(max(prices), 3)
        city_data["station_count"][fuel_key] = len(prices)
    return city_data


# Tokens that stay upper-case when an ALL-CAPS address is tidied: compass points,
# and the highway designators Wisconsin addresses actually use.
_ADDRESS_KEEP_UPPER = {"N", "S", "E", "W", "NE", "NW", "SE", "SW", "US", "WI", "CTH", "STH", "USH"}


def tidy_address_part(text: str) -> str:
    """Title-case one address field, but only when GasBuddy sent it in ALL CAPS.

    Station owners type these in by hand, so most arrive fine ("423 N 17th Ave")
    and are left untouched; the shouting ones ("401 STATE RD") are the exception.
    Not str.title(): that turns "17TH" into "17Th" and "N" is already right.
    Pure/testable.
    """
    if not text or text != text.upper() or not any(c.isalpha() for c in text):
        return text
    words = []
    for word in text.split(" "):
        if word in _ADDRESS_KEEP_UPPER:
            words.append(word)
        elif word[:1].isdigit():
            words.append(word.lower())      # 17TH -> 17th
        else:
            words.append(word.capitalize())
    return " ".join(words)


def posted_time(raw) -> str | None:
    """GasBuddy's postedTime as a UTC instant to the second ("2026-12-12T17:38:58Z"),
    or None when it is missing or unreadable. When a driver reported the price."""
    if not isinstance(raw, str):
        return None
    try:
        t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        return None
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def extract_cheapest_stations(results: list, limit: int = 8) -> list:
    """Cheapest `limit` named stations by regular price, each with its address,
    available fuel prices and, per fuel, when the price was reported (`posted`).
    Pure function (no network) for unit-testing.
    """
    stations = []
    for st in results:
        name = (st.get("name") or "").strip()
        if not name:
            continue
        prices: dict[str, float] = {}
        posted: dict[str, str] = {}
        for pn in st.get("prices", []):
            fuel_key = FUEL_MAP.get(pn.get("fuelProduct"))
            if not fuel_key:
                continue
            node = pn.get("credit") or pn.get("cash") or {}
            try:
                p = float(node.get("price"))
            except (TypeError, ValueError):
                continue
            if 1.0 < p < 10.0:
                prices[fuel_key] = round(p, 3)
                when = posted_time(node.get("postedTime"))
                if when:
                    posted[fuel_key] = when
        if "regular" not in prices:
            continue
        addr = st.get("address") or {}
        address = ", ".join(x for x in [tidy_address_part((addr.get("line1") or "").strip()),
                                        tidy_address_part((addr.get("locality") or "").strip())] if x)
        entry = {"name": name, "prices": prices}
        if address:
            entry["address"] = address
        if posted:
            entry["posted"] = posted
        stations.append(entry)

    stations.sort(key=lambda s: s["prices"]["regular"])
    return stations[:limit]


class RateLimited(Exception):
    """GasBuddy's Cloudflare rate limit is in force for this IP.

    The limit is per-IP and per-endpoint, not per-city, so one city hitting it
    means every remaining city would too — the caller stops rather than working
    through the rest. Carries the server's requested wait so the log can say how
    long the door is shut.
    """

    def __init__(self, retry_after: int):
        super().__init__(f"rate limited for {retry_after}s")
        self.retry_after = retry_after


def retry_after_seconds(header: str | None, attempt: int) -> int:
    """How long to wait after a 429: the server's own Retry-After when it sends
    one, else exponential backoff. Pure/testable.

    GasBuddy's Cloudflare does send it (observed 441s on 2026-09-17). The old
    fixed 8/16/24s backoff therefore retried *inside* the ban window every time:
    each retry was guaranteed to fail and kept re-triggering the rolling window,
    which turned a transient limit into a 22-minute run that scraped 4/22 cities.
    """
    if header:
        try:
            seconds = int(float(header.strip()))
            if seconds > 0:
                return seconds
        except (TypeError, ValueError):
            pass  # Retry-After may be an HTTP-date; fall back to backoff
    return 8 * (attempt + 1)


def scrape_city_graphql(session, city_name: str, search_term: str, headers: dict) -> dict | None:
    """Query GasBuddy GraphQL for a single city and return structured price data.

    Waits out a short HTTP 429 (the server's Retry-After when present);
    raises RateLimited when the wait is longer than RATE_LIMIT_MAX_WAIT.
    """
    lat, lng = CITY_CENTERS[city_name]   # no center, no search: fail loudly, not regionally
    payload = {
        "operationName": "LocationBySearchTerm",
        "query": LOCATION_QUERY,
        "variables": {"maxAge": 0, "search": search_term, "lat": lat, "lng": lng},
    }
    for attempt in range(3):
        try:
            resp = session.post(GASBUDDY_GRAPHQL, json=payload, headers=headers, timeout=20)
            if resp.status_code == 429:
                wait = retry_after_seconds(resp.headers.get("Retry-After"), attempt)
                if wait > RATE_LIMIT_MAX_WAIT:
                    raise RateLimited(wait)
                log.warning("  %s: 429 rate limited — waiting %ds (attempt %d/3)",
                            city_name, wait, attempt + 1)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            body = resp.json()
            break
        except RateLimited:
            raise           # IP-wide: the caller aborts, it isn't this city's problem
        except Exception as e:
            log.warning("  %s: request failed — %s", city_name, e)
            return None
    else:
        # Three waits inside the window and still throttled: treat it as the
        # IP-wide limit it is instead of burning the remaining cities on it.
        raise RateLimited(RATE_LIMIT_MAX_WAIT)

    try:
        results = body["data"]["locationBySearchTerm"]["stations"]["results"]
    except (KeyError, TypeError):
        log.warning("  %s: unexpected response shape", city_name)
        return None

    city_data = parse_station_results(results)
    if city_data is None:
        log.warning("  %s: no usable prices found", city_name)
        return None

    stations = extract_cheapest_stations(results)
    if stations:
        city_data["stations"] = stations

    reg = city_data["current_avg"].get("regular")
    log.info(
        "  %s: reg=$%.3f, mid=$%s, prem=$%s, diesel=$%s (%d stations)",
        city_name, reg,
        f"{city_data['current_avg'].get('mid_grade', 0):.3f}" if city_data["current_avg"].get("mid_grade") else "—",
        f"{city_data['current_avg'].get('premium', 0):.3f}"   if city_data["current_avg"].get("premium")   else "—",
        f"{city_data['current_avg'].get('diesel', 0):.3f}"    if city_data["current_avg"].get("diesel")    else "—",
        len(results),
    )
    return city_data


def compute_statewide(metros: dict) -> dict:
    """Statewide current_avg / low / high across metros.

    current_avg is weighted by station count, so a city's influence scales with how
    many stations it contributes — this equals the pooled mean of every station's
    price (a market-weighted figure), rather than treating each city equally.
    LOCAL_ONLY_CITIES are left out of the average (see that constant).
    low/high stay as the absolute min/max across every city.
    """
    sw: dict = {"current_avg": {}, "low": {}, "high": {}}
    for fuel_key in ["regular", "mid_grade", "premium", "diesel"]:
        weighted_sum = 0.0
        weight = 0
        lows, highs = [], []
        for name, m in metros.items():
            avg = m.get("current_avg", {}).get(fuel_key)
            if avg is None:
                continue
            if name not in LOCAL_ONLY_CITIES:
                count = m.get("station_count", {}).get(fuel_key) or 1
                weighted_sum += avg * count
                weight += count
            if fuel_key in m.get("low", {}):
                lows.append(m["low"][fuel_key])
            if fuel_key in m.get("high", {}):
                highs.append(m["high"][fuel_key])
        if weight:
            sw["current_avg"][fuel_key] = round(weighted_sum / weight, 3)
            if lows:
                sw["low"][fuel_key] = round(min(lows), 3)
            if highs:
                sw["high"][fuel_key] = round(max(highs), 3)
    return sw


def scrape_gasbuddy() -> dict:
    """Scrape all Wisconsin cities from GasBuddy via GraphQL (no proxy needed)."""
    try:
        import curl_cffi.requests  # noqa: F401 — fail fast with a clear message if missing
    except ImportError:
        log.error("curl_cffi is not installed. Run: pip install curl_cffi")
        sys.exit(1)

    log.info("Scraping GasBuddy GraphQL for %d Wisconsin cities...", len(CITIES))

    # Establish a Cloudflare-cleared session + CSRF token (retries transient 403s)
    session, token = establish_session()
    if not token:
        log.error("Could not obtain CSRF token after retries — aborting GasBuddy scrape")
        raise RuntimeError("No CSRF token")

    headers = make_graphql_headers(token)

    # Scrape all cities in two batches with a mid-run pause.
    # GasBuddy rate-limits datacenter IPs (GitHub Actions / Azure) to ~7 requests
    # per minute. We scrape batch 1, wait 90s for the window to reset, then batch 2.
    metros: dict = {}
    city_items = list(CITIES.items())
    batch_size = 7

    rate_limited = False
    rate_limit_wait = 0
    for batch_num, batch_start in enumerate(range(0, len(city_items), batch_size)):
        if rate_limited:
            break
        batch = city_items[batch_start: batch_start + batch_size]
        if batch_num == 0:
            log.info("Batch 1/%d: waiting 60s for rate-limit window...",
                     -(-len(city_items) // batch_size))
            time.sleep(60)
        else:
            log.info("Batch %d: waiting 90s for rate-limit window to reset...", batch_num + 1)
            time.sleep(90)

        for i, (city_name, search_term) in enumerate(batch):
            try:
                data = scrape_city_graphql(session, city_name, search_term, headers)
            except RateLimited as e:
                # Per-IP, so the remaining cities would only feed the window that
                # is already shut. Keep what we have; stale-preservation fills the
                # rest and the run is reported as degraded.
                log.error("GasBuddy is rate-limiting this IP (retry after %ds) — stopping "
                          "after %d/%d cities rather than retrying into the ban",
                          e.retry_after, len(metros), len(CITIES))
                rate_limited = True
                rate_limit_wait = e.retry_after
                break
            if data:
                metros[city_name] = data
            else:
                log.warning("  %s: skipped (no usable data)", city_name)
            if i < len(batch) - 1:
                time.sleep(5)

    # Compute statewide averages (station-count weighted) across all scraped cities
    statewide = compute_statewide(metros)

    reg = statewide["current_avg"].get("regular")
    log.info("Statewide avg: reg=$%s (%d/%d cities scraped)",
             f"{reg:.3f}" if reg else "—", len(metros), len(CITIES))

    today = central_date_key()

    return {
        "source":      "GasBuddy",
        "source_url":  "https://www.gasbuddy.com/gasprices/wisconsin",
        "state":       "Wisconsin",
        "price_date":  today,
        "scraped_at":  datetime.now(timezone.utc).isoformat(),
        "statewide":   statewide,
        "metros":      metros,
        "priority_metros": PRIORITY_METROS,
        "method":      PRICE_METHOD,
        # Transient run health — popped before gas_prices.json is written, then
        # finalized into docs/scrape_status.json by main().
        "run_health": {
            "cities_total":  len(CITIES),
            "cities_fresh":  len(metros),
            "failed_cities": sorted(c for c in CITIES if c not in metros),
            "rate_limited":  rate_limited,
            "rate_limit_wait": rate_limit_wait,   # the server's Retry-After, seconds
        },
    }


# ---------------------------------------------------------------------------
# EIA trend data
# ---------------------------------------------------------------------------

# EIA's API is slow at times: a single 30s read timeout on one series used to drop
# that series from the file, the data contract then failed, and the whole run's
# data -- fresh GasBuddy prices for every city included -- was rolled back (five
# runs between 2026-10-28 and 11-19). So every EIA call retries, and a series that
# still fails keeps its previous values; the freshness checks in source_problems()
# alert if that goes on for days.
EIA_TIMEOUT = 45
EIA_RETRY_WAITS = (5, 15)     # seconds before the 2nd and 3rd attempts


def eia_get(url: str, params: dict | None = None) -> dict:
    """GET an EIA API URL as JSON, retrying timeouts and server errors.

    Raises the last error after len(EIA_RETRY_WAITS) + 1 attempts.
    """
    for attempt in range(len(EIA_RETRY_WAITS) + 1):
        try:
            resp = requests.get(url, params=params, timeout=EIA_TIMEOUT)
            resp.raise_for_status()
            return resp.json()
        except Exception as e:
            if attempt == len(EIA_RETRY_WAITS):
                raise
            log.warning("  EIA request failed (%s) — retrying in %ds", type(e).__name__,
                        EIA_RETRY_WAITS[attempt])
            time.sleep(EIA_RETRY_WAITS[attempt])
    raise AssertionError("unreachable")


def carry_forward_series(result: dict, previous: dict | None, keys) -> list[str]:
    """Fill keys missing from `result` with their values from the previous file.

    Returns the keys carried forward. Pure. A series the API failed to return this
    run is last run's series, not a gap: the widget keeps drawing it and the data
    contract keeps passing, while source_problems() still flags real staleness.
    """
    carried = []
    for k in keys:
        if k not in result and isinstance(previous, dict) and k in previous:
            result[k] = previous[k]
            carried.append(k)
    return carried


def fetch_eia_data(out_dir: str) -> bool:
    """Fetch EIA weekly trend data. Returns True if eia_weekly.json was written."""
    eia_path = os.path.join(out_dir, "eia_weekly.json")
    api_key = os.environ.get("EIA_API_KEY", "")
    if not api_key:
        log.warning("EIA_API_KEY not set, skipping.")
        return False

    log.info("Fetching EIA weekly data (Midwest/PADD 2)...")
    products = EIA_PRODUCTS
    base = "https://api.eia.gov/v2/petroleum/pri/gnd/data/"
    result = {}

    for fuel, code in products.items():
        try:
            url = (
                f"{base}?api_key={api_key}&frequency=weekly&data[0]=value"
                f"&facets[duoarea][]=R20&facets[product][]={code}"
                f"&sort[0][column]=period&sort[0][direction]=asc&length=5000"
            )
            entries = []
            for row in eia_get(url).get("response", {}).get("data", []):
                val = row.get("value")
                if val is not None:
                    try:
                        entries.append({"date": row["period"], "price": float(val)})
                    except (ValueError, KeyError):
                        pass
            entries.sort(key=lambda e: e["date"])
            result[fuel] = entries
            log.info("  EIA %s: %d data points", fuel, len(entries))
        except Exception:
            log.exception("  EIA fetch failed for %s", fuel)

    carried = carry_forward_series(result, load_json_file(eia_path), products)
    if carried:
        log.warning("  EIA weekly: kept previous values for %s", ", ".join(carried))
    if result:
        write_json(eia_path, result)
        log.info("Wrote EIA data to %s", eia_path)
        return True
    return False


# Wisconsin residential heating fuels, for the widget's Home Heating tab.
# Propane and heating oil come from EIA's State Heating Oil and Propane Program:
# a weekly dealer survey that runs October through March only. Natural gas is
# EIA's monthly delivered-to-residential price, published ~3 months late.
HEATING_SERIES = {
    "propane":     {"path": "petroleum/pri/wfr",  "frequency": "weekly",
                    "facets": {"duoarea": "SWI", "product": "EPLLPA", "process": "PRS"}, "length": 320},
    "heating_oil": {"path": "petroleum/pri/wfr",  "frequency": "weekly",
                    "facets": {"duoarea": "SWI", "product": "EPD2F", "process": "PRS"}, "length": 320},
    "natural_gas": {"path": "natural-gas/pri/sum", "frequency": "monthly",
                    "facets": {"duoarea": "SWI", "process": "PRS"}, "length": 36},
}


def parse_eia_rows(rows: list) -> list:
    """EIA v2 data rows -> [{"date", "price"}] sorted ascending, junk dropped. Pure."""
    out = []
    for row in rows or []:
        period, val = row.get("period"), row.get("value")
        if not period or val is None:
            continue
        try:
            out.append({"date": period, "price": float(val)})
        except (ValueError, TypeError):
            continue
    out.sort(key=lambda e: e["date"])
    return out


def fetch_eia_heating(out_dir: str) -> bool:
    """Fetch Wisconsin residential propane, heating oil and natural gas prices.

    Writes docs/eia_heating.json. Each series is independent: if EIA renames one
    code the others still land, and a series that fails is simply absent so the
    widget carries on without it. Returns True if the file was written.
    """
    api_key = os.environ.get("EIA_API_KEY", "")
    if not api_key:
        return False

    log.info("Fetching EIA Wisconsin heating-fuel prices...")
    result: dict = {}
    for name, spec in HEATING_SERIES.items():
        params = {"api_key": api_key, "frequency": spec["frequency"], "data[0]": "value",
                  "sort[0][column]": "period", "sort[0][direction]": "desc",
                  "length": spec["length"]}
        for facet, value in spec["facets"].items():
            params[f"facets[{facet}][]"] = value
        try:
            body = eia_get(f"https://api.eia.gov/v2/{spec['path']}/data/", params)
            series = parse_eia_rows(body.get("response", {}).get("data", []))
            if series:
                result[name] = series
                log.info("  %s: %d points, latest %s = %s", name, len(series),
                         series[-1]["date"], series[-1]["price"])
            else:
                log.warning("  %s: no data returned", name)
        except Exception:
            log.exception("  EIA heating fetch failed for %s", name)

    heating_path = os.path.join(out_dir, "eia_heating.json")
    carried = carry_forward_series(result, load_json_file(heating_path), HEATING_SERIES)
    if carried:
        log.warning("  EIA heating: kept previous values for %s", ", ".join(carried))
    if not result:
        return False
    result["fetched_at"] = datetime.now(timezone.utc).isoformat()
    write_json(os.path.join(out_dir, "eia_heating.json"), result)
    log.info("Wrote EIA heating data to %s", os.path.join(out_dir, "eia_heating.json"))
    return True


def latest_eia_value(rows: list) -> tuple | None:
    """Most recent (period, value) from EIA data rows. Pure/testable."""
    best = None
    for row in rows:
        period, val = row.get("period"), row.get("value")
        if period is None or val is None:
            continue
        try:
            v = float(val)
        except (ValueError, TypeError):
            continue
        if best is None or period > best[0]:
            best = (period, v)
    return best


EIA_PRODUCTS = {"regular": "EPMR", "mid_grade": "EPMM", "premium": "EPMP", "diesel": "EPD2D"}
YEAR_AGO_TOLERANCE_DAYS = 10
# Places next door that EIA surveys weekly: Minnesota is one of the few states
# with its own series, Chicago one of the few cities. Gasoline only (EIA has no
# diesel series for either); Chicago sells reformulated gasoline.
NEARBY_AREAS = {"minnesota": "SMN", "chicago": "YORD"}
NEARBY_FUELS = ("regular", "mid_grade", "premium")


def weekly_benchmark(entries: list | None) -> dict | None:
    """Latest reading of a weekly series plus the same week a year earlier. Pure.

    Returns {"price", "as_of"} and, when a reading exists within
    YEAR_AGO_TOLERANCE_DAYS of 52 weeks back, {"year_ago", "year_ago_as_of"}.
    This is the year-over-year comparison the widgets quote: WPR's own in-town
    record began 2026-11-21 (AAA supplied it until its site shut out scrapers).
    """
    pts = []
    for e in entries or []:
        try:
            pts.append((date.fromisoformat(e["date"]), float(e["price"])))
        except (KeyError, TypeError, ValueError):
            continue
    if not pts:
        return None
    pts.sort()
    last_day, last_price = pts[-1]
    out = {"price": round(last_price, 3), "as_of": last_day.isoformat()}
    target = last_day - timedelta(days=364)
    day, price = min(pts, key=lambda p: abs((p[0] - target).days))
    if abs((day - target).days) <= YEAR_AGO_TOLERANCE_DAYS:
        out["year_ago"] = round(price, 3)
        out["year_ago_as_of"] = day.isoformat()
    return out


# Wholesale (spot) prices: EIA's daily Gulf Coast series, the nearest thing to a
# leading indicator it publishes. The week's move is the average of the last
# five trading days against the five before: a single day against a single day
# put a one-day spike straight into the figure (diesel read -52 cents on
# 2026-12-08 because 12-01 was a spike; the averages say -29). Measured
# 2026-12-12 over five years of data, on those averages: a move of 5 cents or
# more was followed by the Midwest retail average moving the same way the next
# week 127 times in 193 for gasoline and 143 in 205 for diesel (about 2 in 3).
# EIA has no Chicago series.
WHOLESALE_SERIES = {"gasoline": "EER_EPMRU_PF4_RGC_DPG", "diesel": "EER_EPD2DXL0_PF4_RGC_DPG"}
WHOLESALE_WINDOW_DAYS = 5      # trading days in each average
WHOLESALE_MAX_SPAN_DAYS = 21   # calendar days the two windows may cover (two weeks plus holidays)


def spot_week_change(rows: list) -> dict | None:
    """This week's average daily spot price and the week before's. Pure.

    {"price", "as_of", "prior", "prior_as_of"}: the mean of the last
    WHOLESALE_WINDOW_DAYS trading days (ending as_of) and of the trading days
    before those (ending prior_as_of). None with fewer than two full windows,
    or when a gap in the series stretches them past WHOLESALE_MAX_SPAN_DAYS.
    """
    pts = []
    for r in rows or []:
        try:
            pts.append((date.fromisoformat(r["period"]), float(r["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    pts.sort()
    n = WHOLESALE_WINDOW_DAYS
    if len(pts) < 2 * n:
        return None
    prior, last = pts[-2 * n:-n], pts[-n:]
    if (last[-1][0] - prior[0][0]).days > WHOLESALE_MAX_SPAN_DAYS:
        return None
    mean = lambda window: round(sum(v for _, v in window) / len(window), 3)
    return {"price": mean(last), "as_of": last[-1][0].isoformat(),
            "prior": mean(prior), "prior_as_of": prior[-1][0].isoformat()}


def load_midwest(out_dir: str) -> dict:
    """The Midwest block of the published eia_context.json ({} if there is none)."""
    return (load_json_file(os.path.join(out_dir, "eia_context.json")) or {}).get("midwest") or {}


def fetch_eia_context(out_dir: str) -> None:
    """Write docs/eia_context.json: the benchmarks Wisconsin is set beside.

      midwest   per fuel, the latest weekly Midwest average and the same week a
                year earlier (from eia_weekly.json, which fetch_eia_data() has
                just written — no extra request)
      national  per fuel, the latest weekly U.S. average
      nearby    Minnesota and the Chicago area, latest weekly gasoline averages
      wti       WTI crude spot
      wholesale gasoline and diesel spot prices on the Gulf Coast: the average
                of the last five trading days and of the five before (the
                "where prices are heading" line)

    Each part is independent: one that fails keeps its previous values.
    """
    api_key = os.environ.get("EIA_API_KEY", "")
    if not api_key:
        return

    context: dict = {}

    weekly = load_json_file(os.path.join(out_dir, "eia_weekly.json")) or {}
    midwest = {fuel: b for fuel in EIA_PRODUCTS if (b := weekly_benchmark(weekly.get(fuel)))}
    if midwest:
        context["midwest"] = midwest

    # U.S. averages, all four fuels in one request (mirrors the Midwest call, duoarea=NUS)
    try:
        url = ("https://api.eia.gov/v2/petroleum/pri/gnd/data/"
               f"?api_key={api_key}&frequency=weekly&data[0]=value&facets[duoarea][]=NUS"
               + "".join(f"&facets[product][]={code}" for code in EIA_PRODUCTS.values())
               + "&sort[0][column]=period&sort[0][direction]=desc&length=24")
        rows = eia_get(url).get("response", {}).get("data", [])
        national = {}
        for fuel, code in EIA_PRODUCTS.items():
            latest = latest_eia_value([r for r in rows if r.get("product") == code])
            if latest:
                national[fuel] = {"price": round(latest[1], 3), "as_of": latest[0]}
        if national:
            context["national"] = national
    except Exception:
        log.exception("EIA national fetch failed")

    # Minnesota and Chicago, three gasoline grades, one request
    try:
        url = ("https://api.eia.gov/v2/petroleum/pri/gnd/data/"
               f"?api_key={api_key}&frequency=weekly&data[0]=value"
               + "".join(f"&facets[duoarea][]={area}" for area in NEARBY_AREAS.values())
               + "".join(f"&facets[product][]={EIA_PRODUCTS[fuel]}" for fuel in NEARBY_FUELS)
               + "&sort[0][column]=period&sort[0][direction]=desc&length=36")
        rows = eia_get(url).get("response", {}).get("data", [])
        nearby = {}
        for place, area in NEARBY_AREAS.items():
            fuels = {}
            for fuel in NEARBY_FUELS:
                latest = latest_eia_value([r for r in rows if r.get("duoarea") == area
                                           and r.get("product") == EIA_PRODUCTS[fuel]])
                if latest:
                    fuels[fuel] = {"price": round(latest[1], 3), "as_of": latest[0]}
            if fuels:
                nearby[place] = fuels
        if nearby:
            context["nearby"] = nearby
    except Exception:
        log.exception("EIA nearby fetch failed")

    # WTI crude spot, weekly (legacy series RWTC)
    try:
        url = ("https://api.eia.gov/v2/petroleum/pri/spt/data/"
               f"?api_key={api_key}&frequency=weekly&data[0]=value"
               "&facets[series][]=RWTC"
               "&sort[0][column]=period&sort[0][direction]=desc&length=1")
        rows = eia_get(url).get("response", {}).get("data", [])
        latest = latest_eia_value(rows)
        if latest:
            context["wti"] = round(latest[1], 2)
            context["wti_as_of"] = latest[0]
    except Exception:
        log.exception("EIA WTI fetch failed")

    # Wholesale gasoline and diesel, daily, both series in one request
    try:
        url = ("https://api.eia.gov/v2/petroleum/pri/spt/data/"
               f"?api_key={api_key}&frequency=daily&data[0]=value"
               + "".join(f"&facets[series][]={code}" for code in WHOLESALE_SERIES.values())
               + "&sort[0][column]=period&sort[0][direction]=desc&length=40")
        rows = eia_get(url).get("response", {}).get("data", [])
        wholesale = {name: w for name, code in WHOLESALE_SERIES.items()
                     if (w := spot_week_change([r for r in rows if r.get("series") == code]))}
        if wholesale:
            context["wholesale"] = wholesale
    except Exception:
        log.exception("EIA wholesale fetch failed")

    ctx_path = os.path.join(out_dir, "eia_context.json")
    carried = carry_forward_series(context, load_json_file(ctx_path),
                                   ["midwest", "national", "nearby", "wti", "wti_as_of", "wholesale"])
    if carried:
        log.warning("  EIA context: kept previous values for %s", ", ".join(carried))
    if context:
        write_json(ctx_path, context)
        log.info("Wrote EIA context: %s", context)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def history_key_date(key: str):
    """Parse an 'mm/dd/yy' history key to a date, or None if it isn't one.

    History keys must never be compared as strings: some legacy entries were written
    unpadded ('3/18/26'), and even padded keys sort month-major, so a string sort
    interleaves months and years.
    """
    try:
        return datetime.strptime(key, "%m/%d/%y").date()
    except (ValueError, TypeError):
        return None


def normalize_history_keys(history: dict) -> dict:
    """Rewrite legacy unpadded keys ('3/18/26') to the canonical '%m/%d/%y' form.

    Self-heals the file so every consumer sees one key format. Unparseable keys are
    dropped — they can't be placed on a timeline anyway.
    """
    normalized = {}
    for key, value in history.items():
        parsed = history_key_date(key)
        if parsed is not None:
            normalized[parsed.strftime("%m/%d/%y")] = value
    return normalized


def load_history(out_dir: str) -> dict:
    """Read gas_prices_history.json, or {} if missing/corrupt."""
    history_path = os.path.join(out_dir, "gas_prices_history.json")
    if os.path.exists(history_path):
        try:
            with open(history_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def update_history(data: dict, out_dir: str) -> bool:
    """Record today's statewide + fresh-metro averages. Returns False if it refused.

    A history file that exists but won't parse is left exactly as it is: writing
    the empty dict load_history() returns would replace months of daily readings
    with `{}` in one commit. Git could restore it, but only if someone noticed —
    so the refusal is reported as a source problem instead.
    """
    history_path = os.path.join(out_dir, "gas_prices_history.json")
    today_key = data.get("price_date", central_date_key())
    loaded = load_history(out_dir)
    if not loaded and os.path.exists(history_path) and os.path.getsize(history_path) > 2:
        log.error("History file exists (%d bytes) but could not be parsed — leaving it "
                  "untouched rather than overwriting it with an empty history",
                  os.path.getsize(history_path))
        return False
    history = normalize_history_keys(loaded)

    entry: dict = {}
    sw = data.get("statewide", {}).get("current_avg", {})
    if sw:
        entry["statewide"] = sw
    for name, md in data.get("metros", {}).items():
        # Don't record stale (preserved) entries in history
        if md.get("stale"):
            continue
        c = md.get("current_avg", {})
        if c:
            entry[name] = c

    if entry:
        entry["method"] = data.get("method", 1)
        history[today_key] = entry

    # Trim oldest-first by date, not by string — a string sort would drop the wrong days.
    if len(history) > 400:
        for k in sorted(history, key=history_key_date)[: len(history) - 400]:
            del history[k]

    write_json(history_path, history)
    log.info("Updated history (%d days)", len(history))
    return True


# ---------------------------------------------------------------------------
# Station history
# ---------------------------------------------------------------------------

# Which stations were cheapest in each city, day by day (regular only), so the
# widget can one day say "cheapest in Wausau on 26 of the last 30 days". Nothing
# reads this file yet: it was started on 2026-12-12 because a track record is
# only worth as many days as it has been kept. Stations are stored once, as
# [name, address], and each day refers to them by position:
#   {"stations": [["Costco", "423 N 17th Ave, Wausau"], ...],
#    "days": {"12/12/26": {"method": 2, "cities": {"Wausau": [[0, 2.999], ...]}}}}
STATION_HISTORY_TOP = 8      # every station gas_prices.json lists per city, so ties at the lowest price are all kept
STATION_HISTORY_DAYS = 200   # about 3 KB a day; 200 days keeps the file near 600 KB


def station_day(metros: dict, stations: list) -> dict:
    """Today's cheapest stations in each fresh city: {city: [[station_index, price], ...]}.

    `stations` is the file's [name, address] list; a station not seen before is
    appended to it (the only side effect). Cities carried forward as stale are
    left out, as they are from the price history.
    """
    index = {tuple(st): i for i, st in enumerate(stations)}
    cities: dict = {}
    for name, md in metros.items():
        if md.get("stale"):
            continue
        rows = []
        for st in (md.get("stations") or [])[:STATION_HISTORY_TOP]:
            price = (st.get("prices") or {}).get("regular")
            if price is None:
                continue
            key = (st.get("name", ""), st.get("address", ""))
            if key not in index:
                index[key] = len(stations)
                stations.append(list(key))
            rows.append([index[key], price])
        if rows:
            cities[name] = rows
    return cities


STATION_RECORD_WINDOW = 30     # days a track record looks back over
STATION_RECORD_MIN_DAYS = 21   # fewer recorded days than this and no record is stated


def station_records(days: dict, stations: list, city: str, today_key: str, method: int) -> dict:
    """How often each station had a city's lowest regular price, alone or tied.

    Looks at the days within STATION_RECORD_WINDOW of `today_key` that were sampled
    with `method` and on which the city was recorded. Returns
    {(name, address): {"low_days": n, "days": m}} for every station that was lowest
    at least once, or {} when fewer than STATION_RECORD_MIN_DAYS days qualify: a
    record over a handful of days is a coincidence, not a record. Prices are
    compared in whole cents, as readers see them. Pure function.
    """
    today = history_key_date(today_key)
    low_days: dict = {}
    counted = 0
    for key, day in days.items():
        age = (today - history_key_date(key)).days
        rows = (day.get("cities") or {}).get(city)
        if not (0 <= age < STATION_RECORD_WINDOW) or day.get("method", 1) != method or not rows:
            continue
        counted += 1
        low = min(round(price * 100) for _, price in rows)
        for index, price in rows:
            if round(price * 100) == low:
                who = tuple(stations[index])
                low_days[who] = low_days.get(who, 0) + 1
    if counted < STATION_RECORD_MIN_DAYS:
        return {}
    return {who: {"low_days": n, "days": counted} for who, n in low_days.items()}


def add_station_records(data: dict, out_dir: str) -> None:
    """Tag each fresh city's listed stations with their track record (`record`),
    from station_history.json as it stands after today's update. A station with
    no lowest-price day, a stale city, or too short a history gets no tag."""
    loaded = load_json_file(os.path.join(out_dir, "station_history.json"))
    if not isinstance(loaded, dict):
        return
    days, stations = loaded.get("days") or {}, loaded.get("stations") or []
    for city, md in data.get("metros", {}).items():
        if md.get("stale"):
            continue
        records = station_records(days, stations, city, data.get("price_date", ""), data.get("method", 1))
        for st in md.get("stations") or []:
            st.pop("record", None)
            record = records.get((st.get("name", ""), st.get("address", "")))
            if record:
                st["record"] = record


def update_station_history(data: dict, out_dir: str) -> bool:
    """Record today's cheapest stations per city. Returns False if it refused.

    Like update_history(), a file that exists but won't parse is left as it is
    rather than replaced with an empty one.
    """
    path = os.path.join(out_dir, "station_history.json")
    loaded = load_json_file(path)
    if not isinstance(loaded, dict):
        if os.path.exists(path) and os.path.getsize(path) > 2:
            log.error("Station history exists (%d bytes) but could not be parsed — leaving it untouched",
                      os.path.getsize(path))
            return False
        loaded = {}
    stations = loaded.get("stations") if isinstance(loaded.get("stations"), list) else []
    days = normalize_history_keys(loaded.get("days") or {})

    cities = station_day(data.get("metros", {}), stations)
    if cities:
        days[data.get("price_date", central_date_key())] = {"method": data.get("method", 1), "cities": cities}
    if len(days) > STATION_HISTORY_DAYS:
        for k in sorted(days, key=history_key_date)[: len(days) - STATION_HISTORY_DAYS]:
            del days[k]

    write_json(path, {"stations": stations, "days": days})
    log.info("Updated station history (%d days, %d stations)", len(days), len(stations))
    return True


# ---------------------------------------------------------------------------
# Newsroom summary — a quotable, auto-generated blurb for WPR
# ---------------------------------------------------------------------------

def _format_long_date(price_date: str) -> str:
    """'mm/dd/yy' -> 'June 4, 2026' (no leading zero, cross-platform)."""
    try:
        dt = datetime.strptime(price_date, "%m/%d/%y")
    except (ValueError, TypeError):
        return price_date or ""
    return f"{dt.strftime('%B')} {dt.day}, {dt.year}"


def history_extreme_note(history: dict, current: float, price_date: str,
                         method: int = PRICE_METHOD) -> str:
    """A 'the highest since June 4' milestone for the statewide regular average.

    Compares today's figure against our own daily history (same GasBuddy source
    as the headline number). Speaks only when the milestone reaches back at
    least 30 days — "highest since Tuesday" is noise — and stays quiet with
    under 60 days of history. Only days sampled the same way (`method`) count,
    so a change of method can't read as a record. Pure/testable. Returns "" when
    there is nothing worth saying.
    """
    today = history_key_date(price_date)
    if not isinstance(current, (int, float)) or today is None:
        return ""
    readings = []
    for key, entry in (history or {}).items():
        d = history_key_date(key)
        v = (entry.get("statewide") or {}).get("regular") if isinstance(entry, dict) else None
        if d is None or d >= today or not isinstance(v, (int, float)) or entry.get("method", 1) != method:
            continue
        readings.append((d, v))
    if len(readings) < 60:
        return ""
    for label, at_least_as_extreme in [("highest", lambda v: v >= current),
                                       ("lowest", lambda v: v <= current)]:
        since = max((d for d, v in readings if at_least_as_extreme(v)), default=None)
        if since is None:
            first = min(d for d, _ in readings)
            months = max(1, round((today - first).days / 30))
            return f"the {label} in WPR's {months} months of tracking"
        if (today - since).days >= 30:
            return f"the {label} since {since.strftime('%B')} {since.day}"
    return ""


def history_reading(history: dict, price_date: str, days: int, slack: int = 3,
                    method: int = PRICE_METHOD) -> float | None:
    """The statewide regular average about `days` before price_date, from our
    own daily history: the reading exactly that far back, or failing that the
    nearest one up to `slack` days earlier. Only days sampled the same way
    (`method`) count. Pure. None when there is no such reading.
    """
    today = history_key_date(price_date)
    if today is None:
        return None
    best = None
    for key, entry in (history or {}).items():
        d = history_key_date(key)
        v = (entry.get("statewide") or {}).get("regular") if isinstance(entry, dict) else None
        if d is None or not isinstance(v, (int, float)) or entry.get("method", 1) != method:
            continue
        back = (today - d).days
        if days <= back <= days + slack and (best is None or back < best[0]):
            best = (back, v)
    return best[1] if best else None


def build_summary(data: dict, history: dict | None = None, midwest: dict | None = None) -> dict:
    """A quotable, plain-language summary the WPR newsroom can drop into articles.

    Headline average is GasBuddy (our station-derived figure). The week and
    month comparisons come from WPR's own daily history of that same figure, so
    they never depend on a second source being reachable. WPR's in-town record
    is younger than a year, so the year-ago comparison is the EIA weekly Midwest
    average against the same week last year (`midwest`, from eia_context.json),
    named as the Midwest's and dropped once that survey is two weeks old. A
    milestone clause ("the highest since June 4") comes
    from our own history when one applies. Pure. Returns {} if there's no
    usable average.
    """
    cur = data.get("statewide", {}).get("current_avg", {}).get("regular")
    if cur is None:
        return {}

    def money(d):
        """Format a price difference: '$1.07' at or above a dollar, else '25¢'."""
        c = round(abs(d) * 100)  # whole cents
        return f"${c / 100:.2f}" if c >= 100 else f"{c}¢"

    def leg(now, prev, ago):
        if prev is None or abs(now - prev) < 0.005:
            return None
        return f"{money(now - prev)} {'higher' if now > prev else 'lower'} than {ago}"

    # Week and month: our own history of the headline figure.
    method = data.get("method", 1)
    price_date = data.get("price_date", "")
    legs = [l for l in (
        leg(cur, history_reading(history or {}, price_date, 7, method=method), "a week ago"),
        leg(cur, history_reading(history or {}, price_date, 30, method=method), "a month ago"),
    ) if l]
    trend = f" That is {' and '.join(legs)}, by WPR's daily tracking." if legs else ""
    # Year: the Midwest survey against itself, while it is recent.
    mw = (midwest or {}).get("regular") or {}
    today = history_key_date(price_date)
    try:
        mw_age = (today - date.fromisoformat(mw.get("as_of", ""))).days if today else None
    except ValueError:
        mw_age = None
    if mw_age is not None and mw_age <= SOURCE_MAX_AGE_DAYS["eia_context"] and mw.get("price") is not None:
        year = leg(mw["price"], mw.get("year_ago"), "a year ago")
        if year:
            trend += f" Across the Midwest, regular is {year}, according to the EIA's weekly survey."

    # Cheapest / priciest metro across all shown cities with a plausible price
    # (includes carried-forward stale ones, which the widget also displays).
    reg = {
        name: md["current_avg"]["regular"]
        for name, md in data.get("metros", {}).items()
        if isinstance(md.get("current_avg", {}).get("regular"), (int, float))
        and 1.0 < md["current_avg"]["regular"] < 10.0
    }
    metro_clause = ""
    if len(reg) >= 2:
        low_city = min(reg, key=reg.get)
        high_city = max(reg, key=reg.get)
        metro_clause = (f" Drivers are finding the lowest metro average in {low_city} "
                        f"(${reg[low_city]:.2f}) and the highest in {high_city} (${reg[high_city]:.2f}).")

    as_of = _format_long_date(data.get("price_date", ""))
    extreme = history_extreme_note(history or {}, cur, data.get("price_date", ""), data.get("method", 1))
    extreme_clause = f" — {extreme}" if extreme else ""
    blurb = (f"Regular gas is averaging ${cur:.2f} a gallon across Wisconsin as of "
             f"{as_of}, according to GasBuddy{extreme_clause}.{trend}{metro_clause}")

    return {
        "as_of": as_of,
        "headline": f"Wisconsin gas averages ${cur:.2f}/gal",
        "blurb": blurb,
    }


# ---------------------------------------------------------------------------
# Data preservation — merge stale cities from previous run
# ---------------------------------------------------------------------------

def recalculate_statewide(data: dict) -> None:
    """Recompute statewide avg/low/high from all metros (fresh + preserved stale)."""
    recomputed = compute_statewide(data.get("metros", {}))
    sw = data.get("statewide", {})
    sw["current_avg"] = recomputed["current_avg"]
    sw["low"]         = recomputed["low"]
    sw["high"]        = recomputed["high"]
    data["statewide"] = sw


# The most a city's regular average may move between two runs before the new
# figure is treated as bad data. Real run-to-run moves are 0-2% (largest seen
# 1.3%); a 15% jump in one run means GasBuddy's search matched somewhere else,
# not that prices moved.
CITY_MAX_MOVE = 0.15


def quarantine_implausible(data: dict, previous_data: dict) -> list[str]:
    """Drop fresh metros whose regular average moved more than CITY_MAX_MOVE
    against the previous run, so merge_with_previous() carries the previous
    figure forward instead. Returns one sentence per suspect (they become
    source problems, so the run alerts). No previous figure → no judgement. Pure.
    """
    # A change of sampling method moves every city at once; that is not a wrong-city
    # scrape, and the previous figures are no reference for the new ones.
    if (previous_data or {}).get("method", 1) != data.get("method", 1):
        return []
    prev_metros = (previous_data or {}).get("metros", {})
    suspects: list[str] = []
    for city, m in list(data.get("metros", {}).items()):
        prev = prev_metros.get(city, {}).get("current_avg", {}).get("regular")
        cur = m.get("current_avg", {}).get("regular")
        if not (isinstance(prev, (int, float)) and isinstance(cur, (int, float)) and prev > 0):
            continue
        move = (cur - prev) / prev
        if abs(move) > CITY_MAX_MOVE:
            log.error("  %s: regular moved %+.0f%% in one run ($%.2f -> $%.2f) — implausible, "
                      "carrying the previous figure forward", city, move * 100, prev, cur)
            del data["metros"][city]
            suspects.append(f"{city}: implausible {move * 100:+.0f}% move in one run "
                            f"(${prev:.2f} -> ${cur:.2f}); previous figure carried forward")
    return suspects


def merge_with_previous(data: dict, previous_data: dict) -> None:
    """Preserve data from the previous run for anything that failed today."""
    if not previous_data:
        return

    if "metros" not in previous_data:
        return

    prev_metros = previous_data["metros"]
    prev_date   = previous_data.get("price_date", "unknown")
    fresh       = data.get("metros", {})
    preserved   = 0

    for city_name, city_data in prev_metros.items():
        if city_name not in fresh:
            stale = dict(city_data)
            stale["stale"]      = True
            stale["stale_from"] = prev_date
            fresh[city_name]    = stale
            preserved += 1

    if preserved:
        log.info("Preserved %d stale cities from previous data (%s)", preserved, prev_date)
        recalculate_statewide(data)


def refresh_summary(output_path: str, previous_data: dict) -> bool:
    """Rebuild the newsroom blurb inside an existing gas_prices.json.

    Used when GasBuddy was skipped or could not be reached. The station-derived
    fields (`statewide`, `metros`, `price_date`, `scraped_at`) are left exactly as
    they were, so the widget's freshness label keeps telling the truth about
    them; only the blurb is rebuilt, because its Midwest year-ago sentence
    follows EIA's weekly survey. The `aaa` and `neighbors` blocks older files
    carry are dropped: AAA was retired as a source on 2026-12-11.

    Returns True if the file was rewritten.
    """
    if not previous_data:
        return False

    updated = {k: v for k, v in previous_data.items() if k not in ("aaa", "neighbors")}
    out_dir = os.path.dirname(os.path.abspath(output_path))
    summary = build_summary(updated, load_history(out_dir), load_midwest(out_dir))
    if summary:
        updated["summary"] = summary
    if updated == previous_data:
        return False

    write_json(output_path, updated, indent=2)
    log.info("Station data left as published — rebuilt the summary only")
    return True


# ---------------------------------------------------------------------------
# Output validation + run-status heartbeat
# ---------------------------------------------------------------------------

def validate_output(data: dict) -> None:
    """Raise ValueError if `data` is unsafe to write as the live gas_prices.json.

    Guards the live file from being clobbered by a malformed scrape.
    """
    for key in ("source", "price_date", "scraped_at", "statewide", "metros"):
        if key not in data:
            raise ValueError(f"missing required key: {key}")
    if not data["metros"]:
        raise ValueError("no metros in output")
    reg = data.get("statewide", {}).get("current_avg", {}).get("regular")
    if not isinstance(reg, (int, float)) or not (1.0 < reg < 10.0):
        raise ValueError(f"statewide regular avg out of plausible range: {reg!r}")


# Statewide regular-gas moves big enough to be a story (dollars), against
# WPR's own reading yesterday and a week ago.
NOTABLE_DAY_MOVE  = 0.05
NOTABLE_WEEK_MOVE = 0.10


def detect_notable_move(data: dict, history: dict) -> dict | None:
    """Flag a statewide regular-gas move big enough to be worth a story.

    Compares the published statewide average with WPR's own history of it
    (yesterday / a week ago, same sampling method). It used AAA's table until
    AAA started refusing the runners (2026-12-04), which silenced the nudge
    entirely. A GasBuddy block leaves price_date and the average unchanged, so
    the same move is reported and the nudge logic treats it as already said.
    Returns the larger qualifying move with a ready-to-quote sentence, or None.
    Pure/testable. Consumed from scrape_status.json by both runners.
    """
    cur = ((data or {}).get("statewide") or {}).get("current_avg", {}).get("regular")
    if not isinstance(cur, (int, float)):
        return None
    price_date, method = data.get("price_date", ""), data.get("method", 1)
    best = None
    for period, days, slack, threshold, phrase in [
        ("day", 1, 0, NOTABLE_DAY_MOVE, "since yesterday"),
        ("week", 7, 3, NOTABLE_WEEK_MOVE, "in the past week"),
    ]:
        prev = history_reading(history, price_date, days, slack, method)
        if prev is None:
            continue
        delta = cur - prev
        if abs(delta) < threshold:
            continue
        if best is None or abs(delta) > abs(best["delta"]):
            cents = round(abs(delta) * 100)
            verb = "jumped" if delta > 0 else "dropped"
            best = {
                "period": period,
                "delta": round(delta, 3),
                "text": (f"Wisconsin regular {verb} {cents}¢ {phrase} "
                         f"(WPR statewide average: ${prev:.2f} -> ${cur:.2f})."),
            }
    return best


# How old each non-GasBuddy source may be before the run reports it. EIA
# publishes weekly (Mondays, holidays slip);
# the heating survey is weekly but only from October to March.
SOURCE_MAX_AGE_DAYS = {"eia_weekly": 14, "eia_context": 14,
                       "eia_heating": 14}


def in_heating_season(today: date) -> bool:
    """When a fresh heating reading is expected: Oct 15 (two weeks' grace for the
    first survey) through the end of March."""
    return (today.month, today.day) >= (10, 15) or today.month <= 3


def source_problems(eia_weekly: dict | None, eia_context: dict | None,
                    eia_heating: dict | None, today: date) -> list[str]:
    """Sources that have quietly stopped updating, as one sentence each. Pure.

    The failure alert used to key on GasBuddy alone, so a renamed EIA code
    would carry the old block forward forever while every run
    reported healthy. Anything listed here makes the run alert.
    """
    problems: list[str] = []

    def days_old(text: str | None, fmt: str) -> int | None:
        try:
            return (today - datetime.strptime(text, fmt).date()).days
        except (TypeError, ValueError):
            return None

    def check(label: str, stamp: str | None, fmt: str, limit: int) -> None:
        age = days_old(stamp, fmt)
        if age is None:
            problems.append(f"{label}: no data")
        elif age > limit:
            problems.append(f"{label}: last updated {stamp} ({age} days ago; limit {limit})")

    weekly = ((eia_weekly or {}).get("regular") or [{}])[-1].get("date")
    check("EIA Midwest weekly", weekly, "%Y-%m-%d", SOURCE_MAX_AGE_DAYS["eia_weekly"])
    national = (((eia_context or {}).get("national") or {}).get("regular") or {}).get("as_of")
    check("EIA national/WTI context", national, "%Y-%m-%d", SOURCE_MAX_AGE_DAYS["eia_context"])
    midwest = (((eia_context or {}).get("midwest") or {}).get("regular") or {})
    if eia_context is not None and midwest.get("year_ago") is None:
        problems.append("EIA Midwest year-ago comparison: no data")
    if in_heating_season(today):
        heating = ((eia_heating or {}).get("propane") or [{}])[-1].get("date")
        check("EIA heating fuels (in season)", heating, "%Y-%m-%d",
              SOURCE_MAX_AGE_DAYS["eia_heating"])
    return problems


def load_json_file(path: str) -> dict | None:
    """Read a docs/*.json file, or None if missing or unparseable."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return None


# A nudge issue is commented (or a closed one superseded) only when the figure has
# moved this much since the issue last reported it. Week-over-week numbers drift a
# cent or two every day; each drift used to count as a "new move" and #53 collected
# a comment per day for a week, and #53 itself only existed because #52 was closed
# on a 33¢ reading and the next day's 34¢ looked new.
NUDGE_MIN_CHANGE = 0.05

# The sentence detect_notable_move() writes, as it appears in an issue thread.
# \S{0,4} in place of the cent sign tolerates the mojibake one encoding hop
# produces ("33Â¢") and the "?" PowerShell 5.1 substitutes when piping.
_NUDGE_RE = re.compile(r"Wisconsin regular (jumped|dropped) (\d+)\S{0,4} (since yesterday|in the past week)")


def parse_nudge_text(text: str) -> dict | None:
    """The most recent move sentence in an issue thread → {"period", "delta"}.

    Scans the whole thread (body + every comment) and takes the last match, so a
    human reply or a closing note after the figure doesn't hide it. None if the
    thread never stated a move. Pure/testable.
    """
    last = None
    for m in _NUDGE_RE.finditer(text or ""):
        last = m
    if not last:
        return None
    sign = 1 if last.group(1) == "jumped" else -1
    return {"period": "day" if last.group(3) == "since yesterday" else "week",
            "delta": round(sign * int(last.group(2)) / 100, 2)}


def nudge_is_new(move: dict, thread_text: str) -> bool:
    """Does `move` deserve a fresh nudge given what the thread already says?

    True when the thread states no move, when the period differs (a day move is
    a different story from a week move), or when the figure has shifted by at
    least NUDGE_MIN_CHANGE. Pure/testable; both runners call it via --nudge-check.
    """
    last = parse_nudge_text(thread_text)
    if last is None:
        return True
    if last["period"] != move.get("period"):
        return True
    return abs(float(move.get("delta", 0)) - last["delta"]) >= NUDGE_MIN_CHANGE - 1e-9


def is_degraded(run_health: dict | None) -> bool:
    """A run is 'degraded' when fewer than half the cities scraped fresh, or when it
    was cut short by GasBuddy's rate limit. The file is still written (stale
    preservation fills the gaps), but either case warrants an alert.

    Rate limiting counts even when most cities got through: the 2026-09-17 evening
    run stopped at 14/22 and reported itself healthy, which is exactly the silent
    quality drop the alerting exists to catch.
    """
    if not run_health:
        return False
    if run_health.get("rate_limited"):
        return True
    total = run_health.get("cities_total", 0)
    fresh = run_health.get("cities_fresh", 0)
    return total > 0 and fresh < total / 2


def write_status(out_dir: str, *, gasbuddy_success: bool, run_health: dict | None,
                 eia_updated: bool,
                 notable_move: dict | None = None, gasbuddy_skipped: bool = False,
                 problems: list[str] | None = None) -> None:
    """Always-written per-run heartbeat consumed by the failure-alert workflow step.

    Not committed (gitignored) — it is read in-job, after the scraper, to decide
    whether to open a GitHub issue.
    """
    status = {
        "last_run":         datetime.now(timezone.utc).isoformat(),
        "gasbuddy_success": gasbuddy_success,
        # True when the run deliberately left the published station data alone
        # because it was already fresh (SKIP_GASBUDDY). Healthy, not a failure.
        "gasbuddy_skipped": gasbuddy_skipped,
        "degraded":         gasbuddy_success and is_degraded(run_health),
        # Non-GasBuddy sources that have stopped updating, or a history file the
        # run refused to overwrite. Any entry makes the alert fire.
        "source_problems":  problems or [],
        "eia_updated":      eia_updated,
        # A statewide move big enough to be a story (see detect_notable_move),
        # or None. Both runners read this to nudge the newsroom.
        "notable_move":     notable_move,
        # Defaults so the alert step always has real numbers to report: when the
        # scrape aborts before reaching any city, run_health is None and the honest
        # count is 0 of all cities — not "?/?".
        "cities_total":     len(CITIES),
        "cities_fresh":     0,
        "failed_cities":    sorted(CITIES),
        "rate_limited":     False,
        "rate_limit_wait":  0,
    }
    if run_health:
        status.update(run_health)
    path = os.path.join(out_dir, "scrape_status.json")
    try:
        write_json(path, status, indent=2)
        log.info("Wrote run status to %s (gasbuddy_success=%s, fresh=%s/%s)",
                 path, gasbuddy_success,
                 status.get("cities_fresh", "?"), status.get("cities_total", "?"))
    except OSError as e:
        log.warning("Failed to write run status: %s", e)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", "-o", default=DEFAULT_OUTPUT)
    parser.add_argument("--nudge-check", action="store_true",
                        help="Read an issue thread on stdin and the last run's notable move from "
                             "scrape_status.json; print 'new', 'same' or 'none'. Used by both runners.")
    args = parser.parse_args()
    out_dir = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(out_dir, exist_ok=True)

    if args.nudge_check:
        status = load_json_file(os.path.join(out_dir, "scrape_status.json")) or {}
        move = status.get("notable_move")
        if not move:
            print("none")
        else:
            print("new" if nudge_is_new(move, sys.stdin.read()) else "same")
        return

    # Load previous data for stale-city preservation
    previous_data: dict = {}
    if os.path.exists(args.output):
        try:
            with open(args.output, "r", encoding="utf-8") as f:
                previous_data = json.load(f)
        except (json.JSONDecodeError, OSError):
            previous_data = {}

    gb_success = False
    history_written = True
    stations_written = True
    suspects: list[str] = []
    run_health: dict | None = None
    # Set by the workflow when the published station data is already fresh and
    # complete (another run landed within the last couple of hours). Two full
    # scrapes close together is what trips GasBuddy's per-IP limit.
    skip_gb = bool(os.environ.get("SKIP_GASBUDDY"))
    try:
        if skip_gb:
            log.info("SKIP_GASBUDDY set — station data is already fresh; refreshing EIA only")
            data = None
        else:
            data = scrape_gasbuddy()
        if data is None:
            refresh_summary(args.output, previous_data)
            fresh_count = -1  # not applicable; skips the publish branch below
        else:
            run_health = data.pop("run_health", None)  # transient — not persisted in gas_prices.json
            suspects = quarantine_implausible(data, previous_data)
            if suspects and run_health is not None:
                run_health["cities_fresh"] = len(data["metros"])
                run_health["failed_cities"] = sorted(c for c in CITIES if c not in data["metros"])
                run_health["suspect_cities"] = [s.split(":")[0] for s in suspects]
            fresh_count = len(data.get("metros", {}))
            merge_with_previous(data, previous_data)
            total_count = len(data.get("metros", {}))
            if run_health is not None:
                run_health["cities_stale_preserved"] = total_count - fresh_count
            log.info("Cities: %d fresh, %d stale preserved, %d total",
                     fresh_count, total_count - fresh_count, total_count)

        if fresh_count == -1:
            pass
        elif fresh_count > 0 and data.get("statewide", {}).get("current_avg"):
            validate_output(data)
            summary = build_summary(data, load_history(out_dir), load_midwest(out_dir))
            if summary:
                data["summary"] = summary
                log.info("Summary: %s", summary["blurb"])
            gb_success = True
            # Station history first: the track records in gas_prices.json count today.
            stations_written = update_station_history(data, out_dir)
            if stations_written:
                add_station_records(data, out_dir)
            write_json(args.output, data, indent=2)
            log.info("Wrote gas prices to %s", args.output)
            history_written = update_history(data, out_dir)
        else:
            # Reached when GasBuddy answered but every city came back empty (e.g. all
            # rate-limited). Same outcome as a hard failure: keep the station prices.
            log.warning("No fresh city data — preserving station prices unchanged")
            refresh_summary(args.output, previous_data)

    except Exception:
        log.exception("GasBuddy scrape failed — station prices stay as published; EIA data still refreshes")
        refresh_summary(args.output, previous_data)

    eia_updated = fetch_eia_data(out_dir)
    fetch_eia_context(out_dir)
    fetch_eia_heating(out_dir)

    # Freshness of everything that isn't GasBuddy, judged from what's on disk now
    # (carried-forward blocks included), so a source that stopped updating shows
    # up here even though the run itself "succeeded".
    published = load_json_file(args.output) or {}
    problems = source_problems(
        load_json_file(os.path.join(out_dir, "eia_weekly.json")),
        load_json_file(os.path.join(out_dir, "eia_context.json")),
        load_json_file(os.path.join(out_dir, "eia_heating.json")),
        central_date(),
    )
    problems.extend(suspects)
    if not history_written:
        problems.append("History file could not be parsed and was left untouched — restore it from git")
    if not stations_written:
        problems.append("Station history file could not be parsed and was left untouched — restore it from git")
    for problem in problems:
        log.warning("Source problem: %s", problem)

    write_status(out_dir, gasbuddy_success=gb_success, run_health=run_health,
                 eia_updated=eia_updated,
                 notable_move=detect_notable_move(published, load_history(out_dir)),
                 gasbuddy_skipped=skip_gb,
                 problems=problems)

    if skip_gb:
        log.info("GasBuddy skipped (data already fresh); EIA data updated.")
    elif not gb_success:
        log.warning("GasBuddy scrape failed; EIA data updated.")
    elif is_degraded(run_health):
        log.warning("Degraded run: only %d/%d cities fresh — output is mostly stale.",
                    run_health.get("cities_fresh"), run_health.get("cities_total"))
    log.info("Done!")


if __name__ == "__main__":
    main()
