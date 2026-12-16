"""
Daily natural gas balance for Germany. Writes docs/data/gas_balance.json for the "Gas" tab of
the energy balance page (docs/balance/).

    supply  = pipeline imports + LNG send-out + domestic production + storage withdrawal
    demand  = pipeline exports + storage injection + consumption
    statistical difference = supply - demand   (line pack, compressor fuel, metering, rounding)

Sources (both free, no key needed):
  * ENTSOG Transparency Platform - daily physical flows at every German entry and exit point
    (cross-border points, LNG terminals, production, storage), reported by the German TSOs.
    https://transparency.entsog.eu
  * Trading Hub Europe (THE) - daily aggregated consumption of the German market area: SLP
    (standard load profile: households and small business) and RLM (metered: industry, power
    plants). https://www.tradinghub.eu  (data from 1 Oct 2021, when THE started)

Cleaning of the ENTSOG flows (the same flow is often reported more than once):
  1. points flagged as pipe-in-pipe or double reporting of another TSO's point are dropped;
  2. one value per point, direction and day (the largest, when two TSOs report the same point);
  3. per border country and direction, a virtual interconnection point (VIP) and the physical
     points behind it are alternatives: the larger of the two sums is used;
  4. identical non-zero values of the same kind on the same day are counted once.
What remains unexplained shows up in the statistical difference, which is published.

Usage:
    python scripts/update_gas_balance.py          # refresh the last weeks
    python scripts/update_gas_balance.py --full   # rebuild everything from 1 Oct 2021
"""
import argparse
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OUT_FILE = Path(__file__).resolve().parent.parent / "docs" / "data" / "gas_balance.json"
ENTSOG = "https://transparency.entsog.eu/api/v1/"
THE = "https://datenservice-api.tradinghub.eu/api/evoq/GetAggregierteVerbrauchsdatenTabelle"
HISTORY_START = dt.date(2021, 10, 1)
REFRESH_DAYS = 45            # ENTSOG values are provisional and get corrected
THE_REFRESH_DAYS = 100       # THE replaces preliminary by final values about two months later
UA = "Mozilla/5.0 (commodities dashboard; github.com/tfridrich/commodities)"

COUNTRIES = ["NO", "RU", "NL", "BE", "FR", "LU", "CH", "AT", "CZ", "PL", "DK"]
# per day, in GWh: imp_XX / exp_XX per country, then these
COLUMNS = [f"imp_{c}" for c in COUNTRIES] + [f"exp_{c}" for c in COUNTRIES] + \
          ["lng", "prod", "sto_out", "sto_in", "slp", "rlm", "the_final"]
SLP_FIELDS = ["slPsyn_H_Gas", "slPana_H_Gas", "slPsyn_L_Gas", "slPana_L_Gas"]
RLM_FIELDS = ["rlMmT_H_Gas", "rlMmT_L_Gas", "rlMoT_H_Gas", "rlMoT_L_Gas"]

T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:6.0f}s] {msg}", flush=True)


def get_json(url, tries=6, allow_404=True):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 404 and allow_404:          # ENTSOG answers 404 for "no data"
                return None
            if attempt == tries - 1:
                raise
            wait = 10 * (attempt + 1) if e.code in (429, 503) else 5 * (attempt + 1)
        except (urllib.error.URLError, TimeoutError):
            if attempt == tries - 1:
                raise
            wait = 5 * (attempt + 1)
        time.sleep(wait)
    return None


# ---------- ENTSOG ----------
def entsog_points():
    """{(operator, point, direction): metadata} for German points, active and deactivated."""
    meta = {}
    for extra in ("", "&isDeactivated=1"):
        js = get_json(f"{ENTSOG}operatorpointdirections?tSOCountry=DE&limit=10000{extra}") or {}
        for m in js.get("operatorpointdirections") or []:
            key = (m["operatorKey"], m["pointKey"], m["directionKey"])
            if key not in meta or not extra:           # active entries win
                meta[key] = m
    return meta


def category(point_type, adjacent, direction):
    pt = point_type or ""
    if pt.startswith("Cross-Border Transmission"):
        if adjacent and adjacent != "DE":
            return ("imp_" if direction == "entry" else "exp_") + adjacent
        return None
    if "Storage" in pt:                    # storage points and cross-border storage (Haidach, 7Fields)
        return "sto_out" if direction == "entry" else "sto_in"
    if "LNG" in pt:
        return "lng" if direction == "entry" else None
    if "production" in pt.lower():
        return "prod" if direction == "entry" else None
    return None                            # final consumers, distribution, trading points: not needed


def entsog_flows(meta, start, end):
    """{gas day: {category: GWh}} for start..end."""
    operators = sorted({k[0] for k in meta if any(t in k[0] for t in ("TSO", "LSO", "PSO"))})
    per_day = {}                           # day -> (point, direction) -> (value kWh, category, is_vip)
    unknown = {}
    for op in operators:
        chunk_start = start
        while chunk_start <= end:
            chunk_end = min(end, chunk_start + dt.timedelta(days=364))
            q = urllib.parse.urlencode({"indicator": "Physical Flow", "periodType": "day",
                                        "from": chunk_start.isoformat(), "to": chunk_end.isoformat(),
                                        "timezone": "CET", "limit": -1, "operatorKey": op})
            js = get_json(f"{ENTSOG}operationaldatas?{q}")
            rows = (js or {}).get("operationaldatas") or []
            for x in rows:
                day = (x.get("periodFrom") or "")[:10]
                if not day or x.get("value") in ("", None):
                    continue
                try:
                    v = float(x["value"])
                except (TypeError, ValueError):
                    continue
                d = dt.date.fromisoformat(day)
                if not (chunk_start <= d <= chunk_end):
                    continue
                m = meta.get((x["operatorKey"], x["pointKey"], x["directionKey"])) or {}
                if (m.get("pipeInPipeWithTsoKey") or "") or (m.get("doubleReportingWithTsoKey") or ""):
                    continue
                cat = category(m.get("pointType") or x.get("pointType"), m.get("adjacentCountry"), x["directionKey"])
                if not m and (x.get("pointType") or "").startswith("Cross-Border"):
                    unknown[x.get("pointLabel")] = unknown.get(x.get("pointLabel"), 0) + 1
                if not cat:
                    continue
                pts = per_day.setdefault(day, {})
                pk = (x["pointKey"], x["directionKey"])
                is_vip = (x.get("pointLabel") or "").startswith("VIP ")
                if pk not in pts or v > pts[pk][0]:
                    pts[pk] = (v, cat, is_vip)
            log(f"ENTSOG {op} {chunk_start}..{chunk_end}: {len(rows)} records")
            chunk_start = chunk_end + dt.timedelta(days=1)
            time.sleep(1.0)
    if unknown:
        print(f"::notice::{len(unknown)} cross-border points without metadata were skipped: "
              + ", ".join(sorted(unknown)[:10]))
    out = {}
    for day, pts in per_day.items():
        groups, seen = {}, set()
        for v, cat, is_vip in pts.values():
            sig = (cat, is_vip, v)
            if v > 0 and sig in seen:      # the same flow reported under two point codes
                continue
            seen.add(sig)
            g = groups.setdefault(cat, [0.0, 0.0])
            g[1 if is_vip else 0] += v / 1e6        # kWh/d -> GWh/d
        out[day] = {cat: (max(g) if cat.startswith(("imp_", "exp_")) else g[0] + g[1])
                    for cat, g in groups.items()}
    return out


# ---------- THE ----------
def the_consumption(start, end):
    """{gas day: (slp GWh, rlm GWh, final?)}."""
    out = {}
    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(end, chunk_start + dt.timedelta(days=365))
        q = urllib.parse.urlencode({"DatumStart": chunk_start.strftime("%m-%d-%Y"),
                                    "DatumEnde": chunk_end.strftime("%m-%d-%Y"), "GasXType_Id": "all"})
        rows = get_json(f"{THE}?{q}", allow_404=False) or []
        for r in rows:
            day = (r.get("gastag") or "")[:10]
            try:
                slp = sum(float(r[f]) for f in SLP_FIELDS) / 1e6
                rlm = sum(float(r[f]) for f in RLM_FIELDS) / 1e6
            except (KeyError, TypeError, ValueError):
                continue
            out[day] = (slp, rlm, (r.get("statusEN") or "").lower() == "final")
        log(f"THE {chunk_start}..{chunk_end}: {len(rows)} days")
        chunk_start = chunk_end + dt.timedelta(days=1)
        time.sleep(1.0)
    return out


def drop_incomplete(days, since):
    """Drop days whose imports or metered consumption are far below the days around them.
    Both sources publish the latest gas day in parts (some operators or RLM data still
    missing), and now and then a day arrives with a gap. Such days are fetched again in the
    next runs, so they come back once complete."""
    keys = sorted(days)
    imp = {d: sum(days[d].get(f"imp_{c}", 0) for c in COUNTRIES) for d in keys}
    rlm = {d: days[d].get("rlm", 0) for d in keys}
    slp = {d: days[d].get("slp", 0) for d in keys}

    def median(vals):
        vals = sorted(v for v in vals if v > 0)
        return vals[len(vals) // 2] if vals else 0

    out = {}
    for i, d in enumerate(keys):
        if d < since:
            out[d] = days[d]
            continue
        around = keys[max(0, i - 7):i] + keys[i + 1:i + 8]
        bad = [name for name, s in (("imports", imp), ("RLM", rlm), ("SLP", slp))
               if s[d] < 0.6 * median(s[a] for a in around)]
        if bad:
            print(f"::notice::{d} left out for now - incomplete {', '.join(bad)} data")
            continue
        out[d] = days[d]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="rebuild the whole history")
    args = ap.parse_args()

    store = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() and not args.full else {}
    old_cols = store.get("columns") or COLUMNS
    days = {d: dict(zip(old_cols, v)) for d, v in (store.get("days") or {}).items()}

    # gas days run 06:00-06:00; only finished ones (yesterday at the latest, German time)
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).date()
    end = today - dt.timedelta(days=1)
    have = sorted(days)
    start = HISTORY_START if (args.full or not have) else \
        max(HISTORY_START, dt.date.fromisoformat(have[-1]) - dt.timedelta(days=REFRESH_DAYS))
    the_start = HISTORY_START if (args.full or not have) else \
        max(HISTORY_START, dt.date.fromisoformat(have[-1]) - dt.timedelta(days=THE_REFRESH_DAYS))

    meta = entsog_points()
    log(f"ENTSOG metadata: {len(meta)} German point directions")
    if not meta:
        sys.exit("ENTSOG returned no point metadata - nothing updated.")
    flows = entsog_flows(meta, start, end)
    cons = the_consumption(the_start, end)

    for day, c in flows.items():
        if c.get("imp_NO", 0) <= 0 and sum(v for k, v in c.items() if k.startswith("imp_")) <= 0:
            continue                      # an incomplete day (no import data yet)
        rec = days.setdefault(day, {})
        for col in COLUMNS[:-3]:           # all flow columns (not slp, rlm, the_final)
            rec[col] = round(c.get(col, 0.0), 1)
    for day, (slp, rlm, final) in cons.items():
        if day in days:
            days[day].update(slp=round(slp, 1), rlm=round(rlm, 1), the_final=1 if final else 0)
    # keep only days that have both flows and consumption
    days = {d: r for d, r in days.items() if "slp" in r and "lng" in r and d <= end.isoformat()}
    days = drop_incomplete(days, since=min(start, the_start).isoformat())
    if not days:
        sys.exit("No complete days - nothing written.")

    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "unit": "GWh per gas day",
        "columns": COLUMNS,
        "countries": COUNTRIES,
        "source": "ENTSOG Transparency Platform (physical flows); Trading Hub Europe (consumption)",
        "days": {d: [days[d].get(c, 0) for c in COLUMNS] for d in sorted(days)},
    }
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    last = max(days)
    r = days[last]
    supply = sum(r.get(f"imp_{c}", 0) for c in COUNTRIES) + r["lng"] + r["prod"] + r["sto_out"]
    demand = sum(r.get(f"exp_{c}", 0) for c in COUNTRIES) + r["sto_in"] + r["slp"] + r["rlm"]
    log(f"Wrote {OUT_FILE.name}: {len(days)} days, latest {last}: supply {supply:,.0f} GWh, "
        f"demand {demand:,.0f} GWh, difference {supply - demand:+,.0f} GWh ({(supply - demand) / demand:+.1%})")


if __name__ == "__main__":
    main()
