"""
Hydro reservoir storage: the energy stored in the water reservoirs and hydro storage plants of the
Alpine countries, the Nordics and the Iberian peninsula, from the ENTSO-E Transparency Platform
(aggregated filling rate of water reservoirs and hydro storage plants, article 16.1.D, document
type A72). One value per bidding zone and week, in MWh of electricity that could be generated.

Writes docs/data/hydro_storage.json for the "Hydro storage" tab of the power page:
    {"updated": ..., "unit": "GWh",
     "regions": {key: {"name": ..., "group": ..., "members": [...], "weeks": {"YYYY-MM-DD": GWh}}}}
The date is the Monday that starts the reporting week (local time). Country and Nordic totals are
the sums of their bidding zones, kept only for weeks in which every zone reported.

Germany, Poland, Czechia, Denmark and the Benelux publish nothing under this item.

Needs ENTSOE_API_KEY. A normal run re-fetches the last weeks (the TSOs sometimes publish late or
correct a week); --since rebuilds from a year, e.g. --since 2015.

Usage:
    python scripts/update_hydro_storage.py
    python scripts/update_hydro_storage.py --since 2015
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download and parsing)

UTC = dt.timezone.utc
OUT_FILE = tb.DATA_DIR / "hydro_storage.json"
FIRST_YEAR = 2015          # ENTSO-E data start (Regulation 543/2013 applied from January 2015)
REFRESH_WEEKS = 10
T0 = time.time()

# bidding zone: (EIC code, name, group)
ZONES = {
    "AT": ("10YAT-APG------L", "Austria", "Alps"),
    "CH": ("10YCH-SWISSGRIDZ", "Switzerland", "Alps"),
    "FR": ("10YFR-RTE------C", "France", "Alps"),
    "IT_NORD": ("10Y1001A1001A73I", "Italy North", "Alps"),
    "NO_1": ("10YNO-1--------2", "Norway NO1 (Oslo)", "Norway"),
    "NO_2": ("10YNO-2--------T", "Norway NO2 (Kristiansand)", "Norway"),
    "NO_3": ("10YNO-3--------J", "Norway NO3 (Trondheim)", "Norway"),
    "NO_4": ("10YNO-4--------9", "Norway NO4 (Tromsø)", "Norway"),
    "NO_5": ("10Y1001A1001A48H", "Norway NO5 (Bergen)", "Norway"),
    "SE_1": ("10Y1001A1001A44P", "Sweden SE1 (Luleå)", "Sweden"),
    "SE_2": ("10Y1001A1001A45N", "Sweden SE2 (Sundsvall)", "Sweden"),
    "SE_3": ("10Y1001A1001A46L", "Sweden SE3 (Stockholm)", "Sweden"),
    "SE_4": ("10Y1001A1001A47J", "Sweden SE4 (Malmö)", "Sweden"),
    "FI": ("10YFI-1--------U", "Finland", "Nordics"),
    "ES": ("10YES-REE------0", "Spain", "Iberia"),
    "PT": ("10YPT-REN------W", "Portugal", "Iberia"),
}
# totals: key -> (name, group, members)
TOTALS = {
    "NO": ("Norway", "Nordics", ["NO_1", "NO_2", "NO_3", "NO_4", "NO_5"]),
    "SE": ("Sweden", "Nordics", ["SE_1", "SE_2", "SE_3", "SE_4"]),
    "NORDIC": ("Nordics (NO, SE, FI)", "Nordics", ["NO_1", "NO_2", "NO_3", "NO_4", "NO_5", "SE_1", "SE_2", "SE_3", "SE_4", "FI"]),
}


def log(msg):
    print(f"[{time.time() - T0:6.0f} s] {msg}", flush=True)


def week_key(t):
    """ENTSO-E weeks start on Monday 00:00 local time (Sunday 22:00/23:00 UTC, Monday 00:00 in
    Lisbon). Adding 12 hours lands on that Monday in every European time zone."""
    d = (t + dt.timedelta(hours=12)).date()
    return (d - dt.timedelta(days=d.weekday())).isoformat()


def parse_a72(xml):
    """{week Monday: MWh} from an A72 document."""
    out = {}
    for root in tb.xml_roots(xml):
        ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
        if root.tag.endswith("Acknowledgement_MarketDocument"):
            continue
        for ts in root.iter(f"{ns}TimeSeries"):
            for period in ts.iter(f"{ns}Period"):
                start = tb.iso_to_utc(period.find(f"{ns}timeInterval/{ns}start").text)
                res = period.find(f"{ns}resolution").text.strip()
                step = dt.timedelta(days=7) if res == "P7D" else None
                if step is None:
                    continue
                for pt in period.iter(f"{ns}Point"):
                    q = pt.find(f"{ns}quantity")
                    if q is None or not q.text:
                        continue
                    pos = int(pt.find(f"{ns}position").text)
                    out[week_key(start + step * (pos - 1))] = float(q.text)
    return out


def fetch_zone(token, eic, first, last):
    """{week Monday: MWh} for the days first..last, one request per calendar year."""
    out = {}
    for y in range(first.year, last.year + 1):
        a = max(first, dt.date(y, 1, 1)) - dt.timedelta(days=7)
        b = min(last, dt.date(y, 12, 31)) + dt.timedelta(days=1)
        xml = tb.fetch_xml(token, {"documentType": "A72", "processType": "A16", "in_Domain": eic,
                                   "periodStart": a.strftime("%Y%m%d0000"), "periodEnd": b.strftime("%Y%m%d0000")})
        if xml is None:
            raise RuntimeError(f"no answer for {y}")
        out.update(parse_a72(xml))
        time.sleep(0.3)
    return out


def build(zone_weeks):
    """Output regions: totals first, then the single zones."""
    regions = {}
    for key, (name, group, members) in TOTALS.items():
        have = [zone_weeks.get(m, {}) for m in members]
        weeks = set.intersection(*(set(h) for h in have)) if all(have) else set()
        regions[key] = {"name": name, "group": group, "members": members,
                        "weeks": {w: round(sum(h[w] for h in have) / 1000, 1) for w in sorted(weeks)}}
    for key, (_, name, group) in ZONES.items():
        w = zone_weeks.get(key, {})
        regions[key] = {"name": name, "group": group, "members": [key],
                        "weeks": {d: round(v / 1000, 1) for d, v in sorted(w.items())}}
    return regions


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=int, help="rebuild from this year (e.g. 2015)")
    args = ap.parse_args()
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        print("::warning::No ENTSOE_API_KEY - hydro storage not updated.")
        return
    old = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    zone_weeks = {k: {d: v * 1000 for d, v in (old.get("regions", {}).get(k, {}).get("weeks") or {}).items()}
                  for k in ZONES}
    today = dt.datetime.now(UTC).date()
    for k, (key, (eic, name, _)) in enumerate(ZONES.items(), 1):
        have = zone_weeks.get(key, {})
        if args.since:
            first = dt.date(args.since, 1, 1)
        elif not have or min(have) > f"{FIRST_YEAR}-01-31":
            first = dt.date(FIRST_YEAR, 1, 1)        # build the missing history once
        else:
            first = today - dt.timedelta(weeks=REFRESH_WEEKS)
        try:
            fresh = fetch_zone(token, eic, first, today)
        except Exception as e:  # noqa: BLE001 - keep the other zones going
            print(f"::warning::hydro storage {key}: {e}")
            continue
        zone_weeks.setdefault(key, {}).update(fresh)
        log(f"{key} ({k}/{len(ZONES)}): {len(fresh)} weeks fetched, latest {max(fresh) if fresh else '-'}")
    out = {"updated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "unit": "GWh",
           "source": "ENTSO-E Transparency Platform, aggregated filling rate of water reservoirs and hydro storage plants (16.1.D)",
           "regions": build(zone_weeks)}
    OUT_FILE.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    log(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e3:.0f} kB)")


if __name__ == "__main__":
    main()
