"""
Residual load (Residuallast) of Germany (DE-LU bidding zone) and Austria: total load minus wind
and solar generation, from the ENTSO-E Transparency Platform (actual total load, A65, and actual
generation per production type, A75: solar B16, wind offshore B18, wind onshore B19).

Writes docs/data/residual_load.json for the "Residual load" tab of the power page:
  - per delivery day: average load, wind, solar and residual load (GW), the lowest and highest
    hour of residual load and of load (GW), hours with negative residual load, and the share of
    wind and solar in the load (%)
  - per month: the average day (24 hourly values, Central European time) of load, wind, solar and
    residual load, and a histogram of the hourly residual load (for duration curves)
  - the hourly values of the last 14 days

All values are hourly averages of the quarter-hours (ENTSO-E publishes Germany per quarter-hour).

Run after scripts/update_tb.py. Needs ENTSOE_API_KEY. The first run builds the history back to
2019, at most MAX_NEW_MONTHS months per run (newest first); later runs refresh the last months.

Usage:
    python scripts/update_residual_load.py                 # refresh, and continue the history
    python scripts/update_residual_load.py --since 2024-01 # rebuild from a month
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download and parsing)

UTC = dt.timezone.utc
OUT_FILE = tb.DATA_DIR / "residual_load.json"
FIRST_MONTH = dt.date(2019, 1, 1)
REFRESH_MONTHS = 3          # the TSOs revise load and generation for a few months
MAX_NEW_MONTHS = 40         # history months fetched per run (keeps a run short)
RECENT_DAYS = 14
ZONES = ["DE_LU", "AT"]
PSR = {"solar": "B16", "wind_off": "B18", "wind_on": "B19"}
BIN_MW = {"DE_LU": 1000, "AT": 250}   # histogram bin width of the hourly residual load
COLUMNS = ["date", "load", "wind", "solar", "res", "res_min", "res_max", "load_min", "load_max", "neg_h", "share"]
T0 = time.time()
# stop fetching older history after this many minutes (the newest months always come first),
# so a slow ENTSO-E day never holds up the whole site update; the rest follows in the next runs
TIME_BUDGET_MIN = float(os.environ.get("TIME_BUDGET_MIN", "15"))


def log(msg):
    print(f"[{time.time() - T0:6.0f} s] {msg}", flush=True)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


def _window(first, last):
    start, end = tb.day_bounds_utc(first, last)
    return {"periodStart": start.strftime("%Y%m%d%H%M"), "periodEnd": end.strftime("%Y%m%d%H%M")}


def _sum_series(xml, keep=lambda ts, find: True):
    out = {}
    for part in tb.parse_series(xml, "quantity", keep).values():
        for t, v in part.items():
            if v is not None:
                out[t] = out.get(t, 0.0) + v
    return out


def fetch_load(token, zone, first, last):
    xml = tb.fetch_xml(token, {"documentType": "A65", "processType": "A16",
                               "outBiddingZone_Domain": tb.BIDDING_ZONE[zone], **_window(first, last)})
    if xml is None:
        raise RuntimeError("no answer for the load")
    return _sum_series(xml)


def fetch_gen(token, zone, psr, first, last):
    xml = tb.fetch_xml(token, {"documentType": "A75", "processType": "A16", "psrType": psr,
                               "in_Domain": tb.BIDDING_ZONE[zone], **_window(first, last)})
    if xml is None:
        raise RuntimeError(f"no answer for {psr}")
    # generation series carry inBiddingZone_Domain; consumption series (none for wind/solar) outBiddingZone
    return _sum_series(xml, lambda ts, find: find("outBiddingZone_Domain.mRID") is None)


def hourly(slots):
    """{utc hour: mean MW} from quarter-hour values."""
    acc = defaultdict(list)
    for t, v in slots.items():
        acc[t.replace(minute=0)].append(v)
    return {h: sum(v) / len(v) for h, v in acc.items()}


def fetch_hours(token, zone, first, last):
    """{utc hour: (load, wind, solar)} in MW for the delivery days first..last."""
    load = hourly(fetch_load(token, zone, first, last))
    time.sleep(0.3)
    gen = {}
    for k, psr in PSR.items():
        if zone == "AT" and k == "wind_off":
            continue
        gen[k] = hourly(fetch_gen(token, zone, psr, first, last))
        time.sleep(0.3)
    wind_hours = set(gen.get("wind_on", {})) | set(gen.get("wind_off", {}))
    out = {}
    for h, ld in load.items():
        if h not in wind_hours:          # without wind data the residual load would be wrong
            continue
        wind = gen.get("wind_on", {}).get(h, 0.0) + gen.get("wind_off", {}).get(h, 0.0)
        solar = gen.get("solar", {}).get(h, 0.0)   # solar is often not reported at night
        out[h] = (ld, wind, solar)
    return out


def summarise(zone, hours, first, last):
    """Daily rows, monthly average days and histograms for the delivery days first..last."""
    by_day, by_month = defaultdict(list), defaultdict(list)
    for h, v in hours.items():
        lt = h.astimezone(tb.MARKET_TZ)
        if first <= lt.date() <= last:
            by_day[lt.date()].append(v)
            by_month[lt.strftime("%Y-%m")].append((lt.hour, v))
    g = lambda x: round(x / 1000, 3)
    days = {}
    for d, vals in by_day.items():
        if len(vals) < 22:               # incomplete day
            continue
        n = len(vals)
        ld = [v[0] for v in vals]
        res = [v[0] - v[1] - v[2] for v in vals]
        ws = sum(v[1] + v[2] for v in vals)
        days[d.isoformat()] = [g(sum(ld) / n), g(sum(v[1] for v in vals) / n), g(sum(v[2] for v in vals) / n),
                               g(sum(res) / n), g(min(res)), g(max(res)), g(min(ld)), g(max(ld)),
                               sum(1 for r in res if r < 0), round(100 * ws / sum(ld), 1) if sum(ld) else None]
    profiles, hist = {}, {}
    w = BIN_MW[zone]
    for m, rows in by_month.items():
        if len(rows) < 24 * 20:          # keep months with at least 20 days
            continue
        acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0])
        hcount = defaultdict(int)
        for hr, (ld, wi, so) in rows:
            a = acc[hr]; a[0] += ld; a[1] += wi; a[2] += so; a[3] += 1
            hcount[int((ld - wi - so) // w) * w] += 1
        prof = {"load": [], "wind": [], "solar": [], "res": []}
        for hr in range(24):
            a = acc.get(hr)
            if not a or not a[3]:
                for k in prof:
                    prof[k].append(None)
                continue
            prof["load"].append(round(a[0] / a[3] / 1000, 2))
            prof["wind"].append(round(a[1] / a[3] / 1000, 2))
            prof["solar"].append(round(a[2] / a[3] / 1000, 2))
            prof["res"].append(round((a[0] - a[1] - a[2]) / a[3] / 1000, 2))
        profiles[m] = prof
        hist[m] = [[b, c] for b, c in sorted(hcount.items())]
    return days, profiles, hist


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="rebuild from this month (YYYY-MM)")
    args = ap.parse_args()
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        print("::warning::No ENTSOE_API_KEY - residual load not updated.")
        return
    old = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    today = dt.datetime.now(UTC).astimezone(tb.MARKET_TZ).date()
    this_month = today.replace(day=1)
    out = {"updated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "unit": "GW", "columns": COLUMNS,
           "bin_mw": BIN_MW, "markets": {}, "profiles": {}, "hist": {}, "recent": {}}
    for zone in ZONES:
        days = {r[0]: r[1:] for r in (old.get("markets") or {}).get(zone, [])}
        profiles = dict((old.get("profiles") or {}).get(zone, {}))
        hist = dict((old.get("hist") or {}).get(zone, {}))
        all_months, m = [], FIRST_MONTH
        while m <= this_month:
            all_months.append(m)
            m = add_months(m, 1)
        if args.since:
            since = dt.date.fromisoformat(args.since + "-01")
            todo = [m for m in all_months if m >= since]
        else:
            refresh = [m for m in all_months if m >= add_months(this_month, -REFRESH_MONTHS)]
            missing = [m for m in all_months if m not in refresh and m.strftime("%Y-%m") not in profiles]
            todo = refresh + sorted(missing, reverse=True)[:MAX_NEW_MONTHS]
            if len(missing) > MAX_NEW_MONTHS:
                log(f"{zone}: {len(missing) - MAX_NEW_MONTHS} older months left for the next runs")
        todo = sorted(set(todo), reverse=True)
        recent, recent_from = {}, today - dt.timedelta(days=RECENT_DAYS)
        for k, m in enumerate(todo, 1):
            if not args.since and m < add_months(this_month, -REFRESH_MONTHS) and time.time() - T0 > TIME_BUDGET_MIN * 60 * (1 if zone == "AT" else 0.7):
                log(f"{zone}: time budget of {TIME_BUDGET_MIN:.0f} min reached - older months follow in the next runs")
                break
            last = min(add_months(m, 1) - dt.timedelta(days=1), today)
            try:
                hours = fetch_hours(token, zone, m, last)
            except Exception as e:  # noqa: BLE001 - keep the other months going
                print(f"::warning::{zone} residual load {m:%Y-%m}: {e}")
                continue
            d, p, h = summarise(zone, hours, m, last)
            days.update(d)
            profiles.update(p)
            hist.update(h)
            for t, v in hours.items():
                if t.astimezone(tb.MARKET_TZ).date() >= recent_from:
                    recent[t] = v
            log(f"{zone} {m:%Y-%m}: {len(d)} days ({k}/{len(todo)} months)")
        out["markets"][zone] = [[dd, *v] for dd, v in sorted(days.items())]
        out["profiles"][zone] = dict(sorted(profiles.items()))
        out["hist"][zone] = dict(sorted(hist.items()))
        if recent:
            ts = sorted(recent)
            t0 = ts[0]
            n = int((ts[-1] - t0).total_seconds() // 3600) + 1
            arr = {"load": [None] * n, "wind": [None] * n, "solar": [None] * n}
            for t in ts:
                i = int((t - t0).total_seconds() // 3600)
                for j, k in enumerate(arr):
                    arr[k][i] = round(recent[t][j] / 1000, 3)
            out["recent"][zone] = {"start": t0.strftime("%Y-%m-%dT%H:%MZ"), "minutes": 60, **arr}
        elif (old.get("recent") or {}).get(zone):
            out["recent"][zone] = old["recent"][zone]
        log(f"{zone}: {len(days)} days in total, latest {max(days) if days else '-'}")
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    log(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
