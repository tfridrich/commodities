"""
Monthly coal balance for Germany. Writes docs/data/coal_balance.json for the "Coal" tab of the
energy balance page (docs/balance/). All sources are Eurostat's open API (no key):

  * nrg_cb_sffm  - monthly balance of solid fossil fuels: hard coal, lignite (brown coal),
                   coke - production, imports, exports, stock change, use in power plants,
                   coke ovens, industry. For Germany these are the official national figures
                   (Statistik der Kohlenwirtschaft / Destatis). History from January 2008.
  * DS-045409    - Comext foreign trade, monthly hard coal imports (customs code 2701) by
                   partner country. For coal arriving via another EU country this is the
                   country of dispatch (mostly the Netherlands: overseas coal transshipped in
                   Rotterdam), not the country where it was mined.
  * nrg_ti_sff   - annual hard coal imports by true country of origin (about 1.5 years lag).

The page adds a daily estimate of coal burned in power plants from the ENTSO-E generation data
the site already keeps (docs/data/generation.json): tonnes per GWh calibrated on the months
where both Eurostat's power-plant coal use and the generation are known.

Usage:
    python scripts/update_coal_balance.py
"""
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

OUT_FILE = Path(__file__).resolve().parent.parent / "docs" / "data" / "coal_balance.json"
API = "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/"
COMEXT = "https://ec.europa.eu/eurostat/api/comext/dissemination/statistics/1.0/data/DS-045409"
SINCE = "2008-01"
UA = "Mozilla/5.0 (commodities dashboard; github.com/tfridrich/commodities)"

FUELS = {"C0100": "hard", "C0200": "lignite", "C0311": "coke"}
BAL = ["IPRD", "IMP", "EXP", "STK_CHG", "STKCL_NAT", "GID_CAL", "GID_OBS", "TI_EHG_MAP", "TI_CO",
       "FC_IND", "FC_IND_IS", "FC_OTH", "STATDIFF"]

T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:5.0f}s] {msg}", flush=True)


def get(url):
    """Eurostat JSON-stat -> list of ({dimension: code}, value), plus the labels."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(req, timeout=240) as r:
                js = json.loads(r.read().decode("utf-8"))
            break
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 4:
                raise
            log(f"{url[:80]}: {e} - retrying")
            time.sleep(10 * (attempt + 1))
    if "id" not in js:
        raise RuntimeError(f"unexpected answer {str(js)[:200]}")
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
    log(f"{url.split('?')[0].rsplit('/', 1)[-1]}: {len(rows)} values (updated {js.get('updated', '?')})")
    return rows, labels


def url(base, **params):
    return f"{base}?{urllib.parse.urlencode({'format': 'JSON', 'lang': 'en', **params}, doseq=True)}"


def is_country(code):
    return len(code) == 2 and code.isalpha() and code.isupper()


def main():
    # 1) monthly balance
    rows, _ = get(url(API + "nrg_cb_sffm", geo="DE", unit="THS_T", siec=list(FUELS), nrg_bal=BAL,
                      sinceTimePeriod=SINCE))
    months = sorted({l["time"] for l, v in rows if l["siec"] == "C0100" and l["nrg_bal"] == "IMP" and v is not None})
    if not months:
        sys.exit("Eurostat returned no coal data - nothing written.")
    pos = {m: i for i, m in enumerate(months)}
    bal = {f: {b: [None] * len(months) for b in BAL} for f in FUELS.values()}
    for l, v in rows:
        if l["time"] in pos and v is not None:
            bal[FUELS[l["siec"]]][l["nrg_bal"]][pos[l["time"]]] = round(v, 3)
    for f in bal:            # drop balance items Eurostat doesn't report for that fuel
        bal[f] = {b: s for b, s in bal[f].items() if any(x not in (None, 0) for x in s)}

    # 2) monthly hard coal imports by country of dispatch (Comext, customs code 2701)
    dispatch, d_months, d_names = {}, [], {}
    try:
        crow, clab = get(url(COMEXT, reporter="DE", product="2701", flow="1", indicators="QUANTITY_IN_100KG",
                             freq="M", sinceTimePeriod=SINCE))
        cm = sorted({l["time"] for l, v in crow if v})
        cm = [m for m in cm if m <= months[-1]]        # only months the balance has (later ones are incomplete)
        cpos = {m: i for i, m in enumerate(cm)}
        for l, v in crow:
            if l["time"] in cpos and v and is_country(l["partner"]):
                dispatch.setdefault(l["partner"], [0.0] * len(cm))[cpos[l["time"]]] = round(v / 1e4, 1)  # 100 kg -> kt
        d_months = cm
        d_names = {p: clab["partner"].get(p, p).split(" (")[0] for p in dispatch}
    except Exception as e:                                # keep the balance even if Comext fails
        print(f"::warning::Comext hard coal imports not updated: {e}")

    # 3) annual hard coal imports by true country of origin
    origin, o_years, o_names = {}, [], {}
    try:
        orow, olab = get(url(API + "nrg_ti_sff", geo="DE", unit="THS_T", siec="C0100", sinceTimePeriod="2008"))
        o_years = sorted({l["time"] for l, v in orow if v})
        opos = {y: i for i, y in enumerate(o_years)}
        for l, v in orow:
            if l["time"] in opos and v and (is_country(l["partner"]) or l["partner"].endswith("_OTH")):
                origin.setdefault(l["partner"], [0.0] * len(o_years))[opos[l["time"]]] = round(v, 1)
        o_names = {p: olab["partner"].get(p, p).split(" (")[0] for p in origin}
    except Exception as e:
        print(f"::warning::annual imports by origin not updated: {e}")

    # fixed set of named countries (fixed colours on the page): Russia always, then the largest
    # others of the latest three years, the rest is "other"
    def featured(series, n, recent, always=("RU",)):
        ranked = sorted((p for p in series if p not in always and not p.endswith("_OTH")),
                        key=lambda p: -sum(series[p][recent]))
        return [p for p in always if p in series] + ranked[:n - len(always)]

    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "unit": "1000 tonnes",
        "source": "Eurostat nrg_cb_sffm, nrg_ti_sff, Comext DS-045409",
        "months": months,
        "hard": bal["hard"], "lignite": bal["lignite"], "coke": bal["coke"],
        "dispatch_months": d_months, "dispatch": dispatch, "dispatch_names": d_names,
        "dispatch_featured": featured(dispatch, 7, slice(-12, None), always=("NL", "RU")) if dispatch else [],
        "origin_years": o_years, "origin": origin, "origin_names": o_names,
        "origin_featured": featured(origin, 7, slice(-3, None)) if origin else [],
    }
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    i, h, lg = len(months) - 1, bal["hard"], bal["lignite"]
    log(f"Wrote {OUT_FILE.name}: {months[0]} to {months[-1]} ({len(months)} months). Latest: hard coal imports "
        f"{h['IMP'][i]:,.0f} kt (power plants {h.get('TI_EHG_MAP', [0] * len(months))[i] or 0:,.0f} kt), "
        f"lignite production {lg['IPRD'][i]:,.0f} kt (power plants {lg.get('TI_EHG_MAP', [0] * len(months))[i] or 0:,.0f} kt); "
        f"dispatch data to {d_months[-1] if d_months else '-'}, origin data to {o_years[-1] if o_years else '-'}")


if __name__ == "__main__":
    main()
