"""
Marktwerte (market values) of solar, wind and hydro power in Germany and Austria.
Writes docs/data/marktwerte.json for the "Marktwerte" tab of the power page, and keeps
docs/data/marktwerte_calc.json (daily sums used for the calculation).

Two kinds of value:

1. Official (Germany): the monthly and annual market values that the four transmission
   system operators publish on netztransparenz.de under the EEG (MW Solar, MW Wind an Land,
   MW Wind auf See, MW steuerbar and the average spot price "MW-EPEX"), read from the
   Netztransparenz web API. Needs the repository secrets NTP_CLIENT_ID and NTP_CLIENT_SECRET.

2. Calculated (Germany and Austria): the generation-weighted average day-ahead price of each
   technology, from ENTSO-E actual generation per type (A75) and the day-ahead prices that
   scripts/update_tb.py stores in docs/data/prices/. This is the method of the Austrian
   Referenzmarktwert (§ 13 EAG; E-Control publishes the same numbers: solar, wind, and hydro
   = run-of-river) and close to the German method, which weights with the TSOs' own feed-in
   extrapolation instead of ENTSO-E's generation data, so the German figures differ by a few
   percent. The calculated values are available daily and for the running month, weeks before
   the official ones. Needs ENTSOE_API_KEY (already used by update_tb.py).

Run after scripts/update_tb.py, so that the newest prices are used.

Usage:
    python scripts/update_marktwerte.py                 # refresh the last months
    python scripts/update_marktwerte.py --since 2019-01 # rebuild the calculated values from a month
"""
import argparse
import csv
import datetime as dt
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download and parsing, stored prices)

UTC = dt.timezone.utc
DATA_DIR = tb.DATA_DIR
OUT_FILE = DATA_DIR / "marktwerte.json"
CALC_FILE = DATA_DIR / "marktwerte_calc.json"

# ENTSO-E production types per zone (key: name on the page)
TECH = {
    "DE_LU": {"solar": "B16", "wind_on": "B19", "wind_off": "B18"},
    "AT": {"solar": "B16", "wind_on": "B19", "hydro": "B11"},
}
FIRST_MONTH = dt.date(2019, 1, 1)   # stored day-ahead prices start here
REFRESH_MONTHS = 4                  # ENTSO-E revises generation for about three months
CHUNK_MONTHS = 3                    # months per ENTSO-E request
DAILY_KEEP_DAYS = 400               # daily values kept in marktwerte.json for the page

NTP_TOKEN_URL = "https://identity.netztransparenz.de/users/connect/token"
NTP_API = "https://ds.netztransparenz.de/api/v1/data"
NTP_FIRST_YEAR = 2012
# Netztransparenz column headers -> keys (values are ct/kWh; stored as EUR/MWh = ct/kWh x 10)
NTP_COLUMNS = [("MW-EPEX", "base"), ("MW Wind Onshore", "wind_on"), ("MW Wind Offshore", "wind_off"),
               ("MW Solar", "solar"), ("MW steuerbar", "steuerbar")]
NTP_YEAR_ROWS = [("JW Wind an Land", "wind_on"), ("JW Wind auf See", "wind_off"), ("JW Solar", "solar"),
                 ("JW steuerbar", "steuerbar"), ("JW", "base")]


def month_start(d):
    return d.replace(day=1)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


# ---------------------------------------------------------------- ENTSO-E generation

def fetch_generation(token, zone, psr, first, last):
    """Actual generation of one production type in MW per UTC quarter-hour {datetime: MW}
    for the delivery days first..last (inclusive)."""
    eic = tb.BIDDING_ZONE[zone]
    out = {}
    start, end = tb.day_bounds_utc(first, last)
    xml = tb.fetch_xml(token, {"documentType": "A75", "processType": "A16", "in_Domain": eic,
                               "psrType": psr, "periodStart": start.strftime("%Y%m%d%H%M"),
                               "periodEnd": end.strftime("%Y%m%d%H%M")})
    if xml is None:
        raise RuntimeError(f"ENTSO-E generation {zone} {psr} {first}..{last}: no answer")
    # generation series carry inBiddingZone_Domain; consumption (pumping) series carry outBiddingZone_Domain
    keep = lambda ts, find: find("outBiddingZone_Domain.mRID") is None
    for series in tb.parse_series(xml, "quantity", keep).values():
        for t, v in series.items():
            if v is not None:
                out[t] = out.get(t, 0.0) + v
    return out


def price_slots(prices, day):
    """Day-ahead prices of one delivery day on the UTC quarter-hour grid {datetime: EUR/MWh}."""
    if day.isoformat() not in prices:
        return None
    minutes, values = prices[day.isoformat()]
    start, _ = tb.day_bounds_utc(day, day)
    out = {}
    for i, p in enumerate(values):
        t0 = start + dt.timedelta(minutes=minutes * i)
        for q in range(max(1, minutes // 15)):
            out[t0 + dt.timedelta(minutes=15 * q)] = p
    return out


def daily_sums(gen, prices, first, last):
    """{date: [MWh, EUR]} from quarter-hour generation (MW) and prices."""
    out = {}
    d = first
    while d <= last:
        ps = price_slots(prices, d)
        if ps:
            mwh = eur = 0.0
            n = 0
            for t, p in ps.items():
                g = gen.get(t)
                if g is None:
                    continue
                n += 1
                mwh += g * 0.25
                eur += g * 0.25 * p
            if n >= 0.9 * len(ps):   # skip days with large gaps in the generation data
                out[d.isoformat()] = [round(mwh, 1), round(eur, 1)]
        d += dt.timedelta(days=1)
    return out


def update_calc(token, calc, since):
    today = dt.datetime.now(UTC).astimezone(tb.MARKET_TZ).date()
    for zone, techs in TECH.items():
        prices = tb.load_prices(zone)
        if not prices:
            print(f"::warning::{zone}: no stored day-ahead prices - run scripts/update_tb.py first")
            continue
        zc = calc.setdefault(zone, {})
        for name, psr in techs.items():
            days = zc.setdefault(name, {})
            if since:
                first = since
            elif days:
                first = min(add_months(month_start(today), -REFRESH_MONTHS),
                            dt.date.fromisoformat(max(days)) + dt.timedelta(days=1))
            else:
                first = FIRST_MONTH
            m = month_start(first)
            got_total = 0
            while m <= today:
                last = min(add_months(m, CHUNK_MONTHS) - dt.timedelta(days=1), today)
                a = max(m, first)
                try:
                    gen = fetch_generation(token, zone, psr, a, last)
                    got = daily_sums(gen, prices, a, last)
                    days.update(got)
                    got_total += len(got)
                except Exception as e:  # noqa: BLE001 - keep the other technologies going
                    print(f"::warning::{zone} {name}: {e}")
                m = add_months(m, CHUNK_MONTHS)
                time.sleep(0.3)
            zc[name] = dict(sorted(days.items()))
            print(f"{zone:6} {name:9} {got_total:5} days from {first}")
    return calc


def base_and_negative(prices):
    """Per day: average day-ahead price (base), and hours with a negative price."""
    out = {}
    for d, (minutes, values) in prices.items():
        if not values:
            continue
        out[d] = [round(sum(values) / len(values), 3), round(sum(1 for v in values if v < 0) * minutes / 60, 2)]
    return out


# ---------------------------------------------------------------- Netztransparenz (official)

def ntp_get(token, path):
    req = urllib.request.Request(f"{NTP_API}/{path}", headers={"Authorization": f"Bearer {token}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read().decode("utf-8-sig", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (400, 404) or attempt == 2:
                raise
        except urllib.error.URLError:
            if attempt == 2:
                raise
        time.sleep(3 * (attempt + 1))
    return ""


def de_number(s):
    s = (s or "").strip()
    if not s:
        return None
    s = s.replace(".", "").replace(",", ".") if "," in s else s
    try:
        return float(s)
    except ValueError:
        return None


def parse_monthly(text):
    """Netztransparenz Format 12: Monat;MW-EPEX in ct/kWh;MW Wind Onshore in ct/kWh;... ->
    {"YYYY-MM": {key: EUR/MWh}}"""
    rows = list(csv.reader(io.StringIO(text), delimiter=";"))
    if not rows:
        return {}
    head = [h.strip() for h in rows[0]]
    cols = {}
    for i, h in enumerate(head):
        for label, key in NTP_COLUMNS:
            if h.startswith(label) and key not in cols:
                cols[key] = i
    if "solar" not in cols:
        raise ValueError("Netztransparenz monthly market values: unexpected header " + ";".join(head)[:200])
    out = {}
    for r in rows[1:]:
        if not r or "/" not in r[0]:
            continue
        try:
            mo, yr = r[0].strip().split("/")
            ym = f"{int(yr):04d}-{int(mo):02d}"
        except ValueError:
            continue
        vals = {k: de_number(r[i]) for k, i in cols.items() if i < len(r)}
        vals = {k: round(v * 10, 3) for k, v in vals.items() if v is not None}
        if vals:
            out[ym] = vals
    return out


def parse_yearly(text):
    """Netztransparenz Format 2: 'Alle Werte in ct/kWh;<year>' then rows 'JW Solar;4,508'."""
    out = {}
    for r in csv.reader(io.StringIO(text), delimiter=";"):
        if len(r) < 2:
            continue
        label = r[0].strip()
        for name, key in NTP_YEAR_ROWS:
            if label == name:
                v = de_number(r[1])
                if v is not None:
                    out[key] = round(v * 10, 3)
    return out


def update_official(store):
    cid, secret = os.environ.get("NTP_CLIENT_ID"), os.environ.get("NTP_CLIENT_SECRET")
    if not (cid and secret):
        print("::notice::No NTP_CLIENT_ID / NTP_CLIENT_SECRET - official German market values not updated.")
        return store
    data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid,
                                   "client_secret": secret}).encode()
    with urllib.request.urlopen(NTP_TOKEN_URL, data, timeout=60) as r:
        token = json.loads(r.read())["access_token"]
    today = dt.date.today()
    months = store.setdefault("months", {})
    first_year = NTP_FIRST_YEAR if not months else today.year - 1
    text = ntp_get(token, f"marktpraemie/01/{first_year}/{today.month:02d}/{today.year}")
    got = parse_monthly(text)
    months.update(got)
    store["months"] = dict(sorted(months.items()))
    print(f"Netztransparenz monthly market values: {len(got)} months, latest {max(got) if got else '-'}")
    years = store.setdefault("years", {})
    want = range(2013, today.year) if not years else range(today.year - 2, today.year)
    for y in want:
        time.sleep(0.6)  # the API allows 2 requests per second
        try:
            v = parse_yearly(ntp_get(token, f"Jahresmarktpraemie/{y}"))
            if v:
                years[str(y)] = v
        except Exception as e:  # noqa: BLE001
            print(f"  annual market values {y}: {e}")
    store["years"] = dict(sorted(years.items()))
    return store


# ---------------------------------------------------------------- output

def monthly_from_daily(days):
    acc = defaultdict(lambda: [0.0, 0.0])
    for d, (mwh, eur) in days.items():
        a = acc[d[:7]]
        a[0] += mwh
        a[1] += eur
    return {m: [round(e / q, 2) if q > 0 else None, round(q)] for m, (q, e) in sorted(acc.items())}


def build_output(calc, official):
    out = {"updated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "unit": "EUR/MWh",
           "official": {"DE_LU": official}, "calc": {}}
    today = dt.datetime.now(UTC).astimezone(tb.MARKET_TZ).date()
    keep_from = (today - dt.timedelta(days=DAILY_KEEP_DAYS)).isoformat()
    for zone, techs in calc.items():
        prices = tb.load_prices(zone)
        bn = base_and_negative(prices)
        # monthly base = average of all day-ahead slots of the month, weighted by slot length
        base_m = defaultdict(lambda: [0.0, 0.0, 0.0])
        for d, (minutes, values) in prices.items():
            b = base_m[d[:7]]
            b[0] += sum(values) * minutes
            b[1] += len(values) * minutes
            b[2] += sum(1 for v in values if v < 0) * minutes / 60
        monthly = {m: {"base": round(s / n, 2), "neg_h": round(neg, 2)} for m, (s, n, neg) in sorted(base_m.items()) if n}
        daily = {d: {"base": v[0], "neg_h": v[1]} for d, v in bn.items() if d >= keep_from}
        for name, days in techs.items():
            for m, (val, mwh) in monthly_from_daily(days).items():
                if m in monthly:
                    monthly[m][name] = val
                    monthly[m][name + "_gwh"] = round(mwh / 1000, 1)
            for d, (mwh, eur) in days.items():
                if d >= keep_from and d in daily and mwh > 0:
                    daily[d][name] = round(eur / mwh, 2)
        out["calc"][zone] = {"monthly": monthly, "daily": dict(sorted(daily.items())),
                             "techs": list(techs)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="rebuild the calculated values from this month (YYYY-MM)")
    args = ap.parse_args()
    since = dt.date.fromisoformat(args.since + "-01") if args.since else None

    calc = json.loads(CALC_FILE.read_text()) if CALC_FILE.exists() else {}
    prev = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    official = (prev.get("official") or {}).get("DE_LU") or {}

    token = os.environ.get("ENTSOE_API_KEY")
    if token:
        calc = update_calc(token, calc, since)
        CALC_FILE.write_text(json.dumps(calc, separators=(",", ":")))
    else:
        print("::warning::No ENTSOE_API_KEY - calculated market values not updated.")
    try:
        official = update_official(official)
    except Exception as e:  # noqa: BLE001 - never lose the calculated values over this
        print(f"::warning::Netztransparenz: {e}")

    out = build_output(calc, official)
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
