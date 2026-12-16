"""
Monthly oil balance for Germany. Writes docs/data/oil_balance.json for the "Oil" tab of the
energy balance page (docs/balance/).

Source: Eurostat monthly oil statistics (open API, no key), which for Germany carry the
official BAFA figures ("Amtliche Mineralöldaten") in machine-readable form - e.g. crude
imports September 2026: 6,877,002 t in both. History from January 2008.

  * nrg_cb_oilm  - monthly supply, transformation and consumption (balance), in 1000 t
  * nrg_ti_oilm  - crude oil imports by country of origin
  * nrg_stk_oilm - closing stocks (total, and EU emergency stocks)

Products balance (Eurostat's own identity, checked against its published values):
  calculated gross inland deliveries = refinery output + recovered/recycled + imports
      - exports - international marine bunkers - stock change (positive = stock build)
      + primary product receipts + interproduct transfers - products transferred - refinery fuel
  statistical difference = calculated - observed gross inland deliveries

Eurostat publishes a new month about two to three months after it ends.

Usage:
    python scripts/update_oil_balance.py
"""
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OUT_FILE = Path(__file__).resolve().parent.parent / "docs" / "data" / "oil_balance.json"
API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
SINCE = "2008-01"
UA = "Mozilla/5.0 (commodities dashboard; github.com/tfridrich/commodities)"

CRUDE = "O4100_TOT"
PRODUCTS = "O4600"
# product split for inland deliveries (the rest of O4600 is shown as "other products")
PRODUCT_SPLIT = {
    "O46711": "Road diesel",
    "O46712": "Heating and other gas oil",
    "O4652": "Motor gasoline",
    "O4661": "Jet fuel (kerosene)",
    "O4640": "Naphtha",
    "O4630": "LPG",
    "O4680": "Fuel oil",
}
CRUDE_BAL = ["IPRD", "IMP", "EXP", "STK_CHG", "RI_OBS", "RI_CAL", "RL"]
PROD_BAL = ["TO_RPI_RO", "RCV_RCY", "IMP", "EXP", "INTMARB", "STK_CHG", "PPR", "IT", "PT", "RF",
            "GID_CAL", "GID_OBS", "STATDIFF"]
STOCKS = {"STK_CL": "total", "STKCL_EUE": "eu_emergency"}
AGGREGATE_PARTNERS = {"TOTAL", "EU27_2020", "EU28", "EXT_EU27_2020", "EXT_EU28", "NSP"}

T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:5.0f}s] {msg}", flush=True)


def get(dataset, **params):
    """Eurostat JSON-stat -> list of ({dimension: code}, value), plus the labels."""
    q = urllib.parse.urlencode({"format": "JSON", "lang": "en", **params}, doseq=True)
    url = f"{API}{dataset}?{q}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                js = json.loads(r.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 4:
                raise
            log(f"{dataset}: {e} - retrying")
            time.sleep(10 * (attempt + 1))
    if "id" not in js:
        raise RuntimeError(f"{dataset}: unexpected answer {str(js)[:200]}")
    dims, sizes = js["id"], js["size"]
    rev = {d: {i: c for c, i in js["dimension"][d]["category"]["index"].items()} for d in dims}
    rows = []
    for k, v in js.get("value", {}).items():
        i, lab = int(k), {}
        for d, s in zip(reversed(dims), reversed(sizes)):
            lab[d] = rev[d][i % s]
            i //= s
        rows.append((lab, v))
    labels = {d: js["dimension"][d]["category"].get("label", {}) for d in dims}
    log(f"{dataset}: {len(rows)} values (updated {js.get('updated', '?')})")
    return rows, labels


def series(rows, months, key_dims):
    """{key: [value per month]} with None where missing."""
    pos = {m: i for i, m in enumerate(months)}
    out = {}
    for lab, v in rows:
        if lab["time"] not in pos:
            continue
        key = tuple(lab[d] for d in key_dims) if len(key_dims) > 1 else lab[key_dims[0]]
        out.setdefault(key, [None] * len(months))[pos[lab["time"]]] = round(v, 3)
    return out


def main():
    base = {"geo": "DE", "unit": "THS_T", "sinceTimePeriod": SINCE}

    crude_rows, _ = get("nrg_cb_oilm", siec=CRUDE, nrg_bal=CRUDE_BAL, **base)
    prod_rows, _ = get("nrg_cb_oilm", siec=[PRODUCTS, *PRODUCT_SPLIT], nrg_bal=PROD_BAL, **base)
    imp_rows, imp_labels = get("nrg_ti_oilm", siec=CRUDE, **base)
    stk_rows, _ = get("nrg_stk_oilm", siec=[CRUDE, PRODUCTS], stk_flow=list(STOCKS), **base)

    # months with crude import data are the months of the balance
    months = sorted({lab["time"] for lab, v in crude_rows if lab["nrg_bal"] == "IMP" and v is not None})
    if not months:
        sys.exit("Eurostat returned no crude import data - nothing written.")

    crude = series(crude_rows, months, ["nrg_bal"])
    prod = series(prod_rows, months, ["siec", "nrg_bal"])
    products = {bal: prod.get((PRODUCTS, bal), [None] * len(months)) for bal in PROD_BAL}
    deliveries = {s: prod.get((s, "GID_OBS"), [None] * len(months)) for s in PRODUCT_SPLIT}

    partners = series(imp_rows, months, ["partner"])
    total_imp = partners.pop("TOTAL", None)
    by_country = {p: vals for p, vals in partners.items()
                  if p not in AGGREGATE_PARTNERS and any((v or 0) > 0 for v in vals)}
    names = {p: imp_labels["partner"].get(p, p) for p in by_country}

    stk = series(stk_rows, months, ["siec", "stk_flow"])
    stocks = {f"{'crude' if s == CRUDE else 'products'}_{STOCKS[f]}": stk.get((s, f), [None] * len(months))
              for s in (CRUDE, PRODUCTS) for f in STOCKS}

    # sanity check: crude imports by country add up to the balance's crude imports
    last = len(months) - 1
    ctry_sum = sum((v[last] or 0) for v in by_country.values())
    bal_imp = crude["IMP"][last] if "IMP" in crude else None
    if bal_imp and abs(ctry_sum - bal_imp) > 0.02 * bal_imp:
        print(f"::warning::{months[last]}: crude imports by country {ctry_sum:,.0f} kt "
              f"vs balance {bal_imp:,.0f} kt")
    # drop trailing months where the products balance is still missing
    while months and products["GID_OBS"][-1] is None:
        log(f"{months[-1]}: products balance not published yet - left out")
        months.pop()
        for d in (crude, products, deliveries, by_country, stocks):
            for k in d:
                d[k] = d[k][:-1]

    # suppliers shown by name in the chart (fixed colours): Norway and Russia always (as on the
    # gas tab), then the six largest other suppliers of the last 12 months; the rest is "other"
    recent = slice(max(0, len(months) - 12), len(months))
    ranked = sorted((p for p in by_country if p not in ("NO", "RU") and not p.endswith("_OTH")),
                    key=lambda p: -sum(v or 0 for v in by_country[p][recent]))
    featured = ["NO", "RU"] + ranked[:6]

    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "featured_partners": featured,
        "unit": "1000 tonnes per month",
        "source": "Eurostat nrg_cb_oilm, nrg_ti_oilm, nrg_stk_oilm (national data from BAFA)",
        "months": months,
        "crude": crude,
        "crude_imports_total": total_imp[:len(months)] if total_imp else None,
        "crude_imports": by_country,
        "partner_names": names,
        "products": products,
        "deliveries": deliveries,
        "product_names": PRODUCT_SPLIT,
        "stocks": stocks,
    }
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    i = len(months) - 1
    top = sorted(by_country, key=lambda p: -(by_country[p][i] or 0))[:3]
    log(f"Wrote {OUT_FILE.name}: {months[0]} to {months[-1]} ({len(months)} months). Latest: crude imports "
        f"{crude['IMP'][i]:,.0f} kt (top: {', '.join(f'{names[p]} {by_country[p][i]:,.0f}' for p in top)}), "
        f"inland deliveries {products['GID_OBS'][i]:,.0f} kt, statistical difference {products['STATDIFF'][i] or 0:+,.0f} kt")


if __name__ == "__main__":
    main()
