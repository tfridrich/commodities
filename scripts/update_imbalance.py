"""
Imbalance prices (Ausgleichsenergiepreise) of Germany (reBAP) and Austria (AE-Preis), from the
ENTSO-E Transparency Platform (document type A85, per quarter-hour). Writes
docs/data/imbalance.json for the "Imbalance" tab of the power page:

  - per delivery day: average, lowest and highest price, standard deviation, hours with a
    negative price, hours above 500 EUR/MWh, and the average and average absolute difference to
    the day-ahead price of the same quarter-hour (from docs/data/prices/, stored by update_tb.py)
  - the quarter-hour prices of the last 14 days, with the day-ahead price, for a detail chart

Germany: one price for both directions (reBAP), published by the four TSOs; since 22 June 2022
under the Germany control area code (before: the DE-LU bidding zone), with the new
PICASSO/ISHM-based method. Austria: APG's imbalance price, one price for both directions.

Run after scripts/update_tb.py. Needs ENTSOE_API_KEY.

Usage:
    python scripts/update_imbalance.py                 # refresh the last months
    python scripts/update_imbalance.py --since 2019-01 # rebuild from a month
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download and parsing, stored prices)

UTC = dt.timezone.utc
OUT_FILE = tb.DATA_DIR / "imbalance.json"
FIRST_MONTH = dt.date(2019, 1, 1)
REFRESH_MONTHS = 3            # APG revises its prices for up to about 2.5 months
RECENT_DAYS = 14
# areas to ask for, newest first; Germany moved to its control area code on 22 June 2022
# (area code, valid from, valid until)
AREAS = {
    "DE_LU": [("10Y1001A1001A83F", dt.date(2022, 6, 22), dt.date(2100, 1, 1)),
              ("10Y1001A1001A82H", dt.date(2000, 1, 1), dt.date(2022, 6, 21))],
    "AT": [("10YAT-APG------L", dt.date(2000, 1, 1), dt.date(2100, 1, 1))],
}
COLUMNS = ["date", "mean", "min", "max", "std", "neg_h", "over500_h", "diff_mean", "diff_abs", "slots"]


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


def fetch_month(token, zone, first, last):
    """Imbalance prices {utc quarter-hour: EUR/MWh} for the delivery days first..last."""
    start, end = tb.day_bounds_utc(first, last)
    out = {}
    for eic, valid_from, valid_to in AREAS[zone]:
        if last < valid_from or first > valid_to:
            continue
        xml = tb.fetch_xml(token, {"documentType": "A85", "controlArea_Domain": eic,
                                   "periodStart": start.strftime("%Y%m%d%H%M"),
                                   "periodEnd": end.strftime("%Y%m%d%H%M")})
        if xml is None:
            continue
        for series in tb.parse_series(xml, "imbalance_Price.amount").values():
            for t, v in series.items():
                if v is not None:
                    out.setdefault(t, v)
        time.sleep(0.3)
    return out


def da_slots(prices, day):
    if day.isoformat() not in prices:
        return {}
    minutes, values = prices[day.isoformat()]
    start, _ = tb.day_bounds_utc(day, day)
    out = {}
    for i, p in enumerate(values):
        t0 = start + dt.timedelta(minutes=minutes * i)
        for q in range(max(1, minutes // 15)):
            out[t0 + dt.timedelta(minutes=15 * q)] = p
    return out


def day_rows(slots, prices, first, last):
    by_day = defaultdict(list)
    for t, v in slots.items():
        d = t.astimezone(tb.MARKET_TZ).date()
        if first <= d <= last:
            by_day[d].append((t, v))
    rows = {}
    for d, tv in by_day.items():
        if len(tv) < 88:                       # incomplete day
            continue
        vals = [v for _, v in tv]
        n = len(vals)
        mean = sum(vals) / n
        std = math.sqrt(sum((v - mean) ** 2 for v in vals) / n)
        da = da_slots(prices, d)
        diffs = [v - da[t] for t, v in tv if t in da]
        rows[d.isoformat()] = [
            round(mean, 2), round(min(vals), 2), round(max(vals), 2), round(std, 2),
            round(sum(1 for v in vals if v < 0) / 4, 2), round(sum(1 for v in vals if v > 500) / 4, 2),
            round(sum(diffs) / len(diffs), 2) if diffs else None,
            round(sum(abs(x) for x in diffs) / len(diffs), 2) if diffs else None, n]
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="rebuild from this month (YYYY-MM)")
    args = ap.parse_args()
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        print("::warning::No ENTSOE_API_KEY - imbalance prices not updated.")
        return
    old = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    today = dt.datetime.now(UTC).astimezone(tb.MARKET_TZ).date()
    out = {"updated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "unit": "EUR/MWh",
           "columns": COLUMNS, "markets": {}, "recent": {}}
    for zone in AREAS:
        prices = tb.load_prices(zone)
        days = {r[0]: r[1:] for r in (old.get("markets") or {}).get(zone, [])}
        if args.since:
            first = dt.date.fromisoformat(args.since + "-01")
        elif days:
            first = min(add_months(today.replace(day=1), -REFRESH_MONTHS),
                        dt.date.fromisoformat(max(days)) + dt.timedelta(days=1))
        else:
            first = FIRST_MONTH
        m, n_new, recent = first.replace(day=1), 0, {}
        recent_from = today - dt.timedelta(days=RECENT_DAYS)
        while m <= today:
            last = min(add_months(m, 1) - dt.timedelta(days=1), today)
            a = max(m, first)
            try:
                slots = fetch_month(token, zone, a, last)
            except Exception as e:  # noqa: BLE001 - keep the other months going
                print(f"::warning::{zone} imbalance {a:%Y-%m}: {e}")
                m = add_months(m, 1)
                continue
            got = day_rows(slots, prices, a, last)
            days.update(got)
            n_new += len(got)
            for t, v in slots.items():
                if t.astimezone(tb.MARKET_TZ).date() >= recent_from:
                    recent[t] = v
            m = add_months(m, 1)
        # recent quarter-hours: refetch if the refresh window did not cover them
        if not recent:
            try:
                for t, v in fetch_month(token, zone, recent_from, today).items():
                    recent[t] = v
            except Exception as e:  # noqa: BLE001
                print(f"::warning::{zone} recent imbalance prices: {e}")
        out["markets"][zone] = [[d, *v] for d, v in sorted(days.items())]
        if recent:
            ts = sorted(recent)
            t0 = ts[0]
            n = int((ts[-1] - t0).total_seconds() // 900) + 1
            imb = [None] * n
            for t in ts:
                imb[int((t - t0).total_seconds() // 900)] = round(recent[t], 2)
            da = [None] * n
            d = t0.astimezone(tb.MARKET_TZ).date()
            while d <= today + dt.timedelta(days=1):
                for t, p in da_slots(prices, d).items():
                    i = int((t - t0).total_seconds() // 900)
                    if 0 <= i < n:
                        da[i] = round(p, 2)
                d += dt.timedelta(days=1)
            out["recent"][zone] = {"start": t0.strftime("%Y-%m-%dT%H:%MZ"), "minutes": 15, "imbalance": imb, "day_ahead": da}
        last_day = max(days) if days else "-"
        print(f"{zone:6} {n_new:5} days from {first}, {len(days)} in total, latest {last_day}")
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    print(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
