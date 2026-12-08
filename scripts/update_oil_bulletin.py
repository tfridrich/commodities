"""Weekly consumer prices of petroleum products (EU Weekly Oil Bulletin) for Germany, Austria
and the EU average.

Source: European Commission, DG ENER, Weekly Oil Bulletin - "Prices history" workbook
(https://energy.ec.europa.eu/data-and-analysis/weekly-oil-bulletin_en). Published every week
(usually on Tuesday/Wednesday for prices of the Monday), free to use with attribution.

The workbook has a sheet "Prices with taxes" and a sheet "Prices wo taxes", one row per week
(newest first, back to 2005) and one block of columns per country (EU_, AT_, DE_, ...), prices
in EUR per 1000 litres. The sheet "VAT" has the VAT rate per country since a date, which lets
the page split the taxes into VAT and the rest (excise duty, CO2 price, stockholding fees...).

Usage:
  python scripts/update_oil_bulletin.py               # download the latest workbook
  python scripts/update_oil_bulletin.py --file X.xlsx # use a workbook you downloaded yourself
Writes docs/data/oil_bulletin.json.
"""
import argparse
import datetime as dt
import io
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "oil_bulletin.json"

PAGE = "https://energy.ec.europa.eu/data-and-analysis/weekly-oil-bulletin_en"
# direct link to the history workbook (the EC keeps this document id; the page is the fallback)
DIRECT = ("https://energy.ec.europa.eu/document/download/906e60ca-8b6a-44e7-8589-652854d2fd3f_en"
          "?filename=Weekly_Oil_Bulletin_Prices_History_maticni_4web.xlsx")
UA = "commodities-site/1.0 (+https://tfridrich.github.io/commodities/; weekly update via GitHub Actions)"

COUNTRIES = {"DE": "Germany", "AT": "Austria", "EU": "EU average"}
PRODUCTS = {"euro95": "Euro-super 95", "diesel": "Diesel", "heating_oil": "Heating oil"}


def log(*a):
    print(*a, flush=True)


def http_get(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
            with urllib.request.urlopen(req, timeout=90) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            log(f"  attempt {i + 1}/{tries} failed: {e}")
            time.sleep(4 * (i + 1))
    raise last


def download():
    """Return the bytes of the history workbook: direct link first, else the link on the page."""
    log("Downloading the Weekly Oil Bulletin price history ...")
    try:
        b = http_get(DIRECT)
        if b[:2] == b"PK":
            return b
        log("  direct link did not return an xlsx file")
    except Exception as e:  # noqa: BLE001
        log(f"  direct link failed: {e}")
    log("  looking for the link on the bulletin page ...")
    html = http_get(PAGE).decode("utf-8", "replace")
    links = re.findall(r'href="([^"]+)"', html)
    hits = [l for l in links if "history" in l.lower() and ("xlsx" in l.lower() or "download" in l.lower())]
    if not hits:
        raise RuntimeError("no link to the price history found on " + PAGE)
    url = hits[0].replace("&amp;", "&")
    if url.startswith("/"):
        url = "https://energy.ec.europa.eu" + url
    log(f"  found {url}")
    b = http_get(url)
    if b[:2] != b"PK":
        raise RuntimeError("the linked file is not an xlsx workbook")
    return b


def r2(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f or f <= 0 else round(f, 2)


def read_prices(ws, kind):
    """kind = 'with' or 'wo'. Returns {date_iso: {(ctr, product): value}}."""
    rows = ws.iter_rows(values_only=True)
    head = [str(c) if c is not None else "" for c in next(rows)]
    want = {}
    for i, name in enumerate(head):
        m = re.match(r"^([A-Z]{2})_price_(?:with_tax|wo_tax)_(\w+)$", name)
        if m and m.group(1) in COUNTRIES and m.group(2) in PRODUCTS:
            want[i] = (m.group(1), m.group(2))
    if len(want) < len(COUNTRIES) * len(PRODUCTS):
        found = sorted(set(want.values()))
        raise RuntimeError(f"sheet {ws.title!r}: expected columns not found (have {found})")
    out = {}
    for r in rows:
        d = r[0]
        if not isinstance(d, (dt.datetime, dt.date)):
            continue
        day = (d.date() if isinstance(d, dt.datetime) else d).isoformat()
        out[day] = {k: r2(r[i]) for i, k in want.items() if i < len(r)}
    log(f"  {ws.title}: {len(out)} weeks")
    return out


def read_vat(wb):
    """{ctr: [[since_iso, rate_pct], ...]} oldest first, rate for Euro-super 95 / diesel / heating oil."""
    if "VAT" not in wb.sheetnames:
        return {}
    out, cur = {}, None
    for r in list(wb["VAT"].iter_rows(values_only=True))[4:]:
        if r and r[0]:
            cur = str(r[0]).rstrip("_")
        if cur not in COUNTRIES or cur == "EU" or len(r) < 5 or not isinstance(r[1], (dt.datetime, dt.date)):
            continue
        since = (r[1].date() if isinstance(r[1], dt.datetime) else r[1]).isoformat()
        rates = [float(x) if isinstance(x, (int, float)) else None for x in r[2:5]]
        out.setdefault(cur, []).append([since, *rates])
    for k in out:
        out[k].sort()
    return out


def build(xlsx_bytes):
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    w = read_prices(wb["Prices with taxes"], "with")
    wo = read_prices(wb["Prices wo taxes"], "wo")
    vat = read_vat(wb)
    days = sorted(set(w) | set(wo))
    # drop trailing weeks with no data at all (the newest row can be a placeholder)
    while days and not any(v for v in (w.get(days[-1]) or {}).values()):
        days.pop()
    countries = {}
    for c, name in COUNTRIES.items():
        entry = {"name": name}
        for p in PRODUCTS:
            entry[p] = {"with": [(w.get(d) or {}).get((c, p)) for d in days],
                        "wo": [(wo.get(d) or {}).get((c, p)) for d in days]}
        if c in vat:
            entry["vat"] = vat[c]
        countries[c] = entry
    return {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "European Commission, DG ENER - Weekly Oil Bulletin (prices history)",
        "source_url": PAGE,
        "unit": "EUR/1000 l",
        "products": PRODUCTS,
        "dates": days,
        "countries": countries,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", help="use this workbook instead of downloading")
    a = ap.parse_args()
    t0 = time.time()
    data = Path(a.file).read_bytes() if a.file else download()
    log(f"  workbook: {len(data) / 1e6:.1f} MB ({time.time() - t0:.0f} s)")
    out = build(data)
    if len(out["dates"]) < 100:
        log("Too few weeks parsed - keeping the old file.")
        return 1
    if OUT.exists():
        try:
            old = json.loads(OUT.read_text())
            if old.get("dates") and old["dates"][-1] > out["dates"][-1]:
                log("The downloaded workbook is older than the saved data - keeping the old file.")
                return 0
        except Exception:  # noqa: BLE001
            pass
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")))
    de = out["countries"]["DE"]
    log(f"Wrote {OUT.relative_to(ROOT)}: {len(out['dates'])} weeks, {out['dates'][0]} to {out['dates'][-1]}; "
        f"DE Euro-super 95 {de['euro95']['with'][-1]} EUR/1000 l, diesel {de['diesel']['with'][-1]} "
        f"({time.time() - t0:.0f} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
