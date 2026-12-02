"""
Gas storage levels for the EU, Germany and Austria from GIE AGSI+ (Aggregated Gas Storage
Inventory, Gas Infrastructure Europe). Writes docs/data/gas_storage.json for the "Gas storage"
tab of the fuels page (docs/oil-gas/).

AGSI+ publishes every gas day (06:00 to 06:00 CET) the gas in storage, the filling level, the
working gas volume and the injection and withdrawal of every storage operator, aggregated by
country and for the EU, at 18:00 CET the following day (with corrections later on).

The API is free but needs a personal key: register at https://agsi.gie.eu/account and store the
key as the repository secret GIE_API_KEY. GIE requires the data source to be named ("GIE AGSI+"),
which the page does.

Usage:
    python scripts/update_gas_storage.py          # refresh the last weeks
    python scripts/update_gas_storage.py --full   # download the whole history (from 2011)
"""
import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OUT_FILE = Path(__file__).resolve().parent.parent / "docs" / "data" / "gas_storage.json"
API = "https://agsi.gie.eu/api"
HISTORY_START = dt.date(2011, 1, 1)
REFRESH_DAYS = 30          # AGSI+ data are corrected for some days after publication
PAGE_SIZE = 300
UA = "Mozilla/5.0 (commodities dashboard; github.com/tfridrich/commodities)"

REGIONS = {                # key on the page: (query parameters, name)
    "EU": ([{"type": "eu"}, {"country": "eu"}], "European Union"),   # tried in turn
    "DE": ([{"country": "DE"}], "Germany"),
    "AT": ([{"country": "AT"}], "Austria"),
}
# stored per gas day: [filling level %, gas in storage TWh, injection GWh/d, withdrawal GWh/d,
# working gas volume TWh]
COLUMNS = ["full_pct", "storage_twh", "injection_gwh", "withdrawal_gwh", "wgv_twh"]
FIELDS = ["full", "gasInStorage", "injection", "withdrawal", "workingGasVolume"]


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f


def get_page(key, params, page):
    q = urllib.parse.urlencode({**params, "page": page, "size": PAGE_SIZE})
    req = urllib.request.Request(f"{API}?{q}", headers={"x-key": key, "User-Agent": UA, "Accept": "application/json"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                sys.exit(f"AGSI+ rejected the API key (HTTP {e.code}). Check the GIE_API_KEY secret.")
            if attempt == 3:
                raise
        except urllib.error.URLError:
            if attempt == 3:
                raise
        time.sleep(5 * (attempt + 1))
    return {}


def fetch_region(key, params, start, end):
    """{gas day: [values per COLUMNS]} for start..end."""
    out = {}
    base = {**params, "from": start.isoformat(), "to": end.isoformat()}
    page, last = 1, 1
    while page <= last:
        js = get_page(key, base, page)
        last = int(js.get("last_page") or 1)
        for row in js.get("data") or []:
            day = row.get("gasDayStart")
            vals = [num(row.get(f)) for f in FIELDS]
            if not day or vals[0] is None:
                continue
            if not (0 <= vals[0] <= 105):
                print(f"::warning::AGSI+ {params}: implausible filling level {vals[0]} on {day} - skipped")
                continue
            out[day] = [round(v, 4) if v is not None else None for v in vals]
        page += 1
        time.sleep(1.0)   # be gentle; the API limits requests per minute
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="download the whole history")
    args = ap.parse_args()
    key = os.environ.get("GIE_API_KEY")
    if not key:
        print("::warning::No GIE_API_KEY secret - gas storage levels not updated. "
              "Register for free at https://agsi.gie.eu/account and add the key as repository secret GIE_API_KEY.")
        return
    store = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    store.setdefault("regions", {})
    today = dt.date.today()
    failed = 0
    for rk, (params, name) in REGIONS.items():
        reg = store["regions"].setdefault(rk, {"name": name, "data": {}})
        reg["name"] = name
        have = reg.get("data") or {}
        start = HISTORY_START if (args.full or not have) else \
            dt.date.fromisoformat(max(have)) - dt.timedelta(days=REFRESH_DAYS)
        got, err = {}, None
        for p in params:
            try:
                got = fetch_region(key, p, start, today)
            except Exception as e:  # noqa: BLE001 - keep the other regions going
                err = e
            if got:
                break
        if not got:
            print(f"::warning::AGSI+ {name}: no data ({err or 'empty answer'})")
            failed += 1
            continue
        have.update(got)
        reg["data"] = dict(sorted(have.items()))
        latest = max(have) if have else "-"
        print(f"{rk:3} {name:15} {len(got):5} days from {start}, latest {latest}: "
              f"{have[latest][0] if have else '-'}% full")
    store["updated"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    store["columns"] = COLUMNS
    store["source"] = "GIE AGSI+ (Gas Infrastructure Europe), https://agsi.gie.eu"
    OUT_FILE.write_text(json.dumps(store, separators=(",", ":")))
    print(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.2f} MB)")
    if failed == len(REGIONS):
        sys.exit(1)


if __name__ == "__main__":
    main()
