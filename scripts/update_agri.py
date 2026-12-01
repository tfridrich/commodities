"""
Daily update of coffee, cocoa and vegetable oil prices for the agriculture page (docs/agri/).
Writes docs/data/agri.json and docs/data/agri_curves.json.

Sources (no API keys needed)
  - Sina Finance global futures (daily closes of the continuous contracts)
        FCPO   MYR/t      Bursa Malaysia crude palm oil, 3rd month (the benchmark)
        BO     USc/lb     CBOT soybean oil
  - Sina Finance Chinese futures (daily settlement prices, incl. 9% VAT on edible oils)
        P0     CNY/t      DCE RBD palm olein
        Y0     CNY/t      DCE soybean oil
        OI0    CNY/t      ZCE rapeseed oil
    and their forward curves (P, Y, OI contract months).
  - IMF Primary Commodity Prices via FRED (monthly averages): coffee (arabica, robusta),
    cocoa, palm, soybean, rapeseed, sunflower and olive oil.
  - World Bank Commodity Price Data ("Pink Sheet", monthly, CC BY 4.0): coconut oil and
    groundnut (peanut) oil, which the IMF does not cover. Needs openpyxl.
  - ECB euro reference rates (USD, CNY and MYR per EUR).

Daily ICE coffee and cocoa futures (New York and London) have no free source that answers
requests from GitHub, so coffee and cocoa are monthly only.

The fetch, retry, merge and curve logic is shared with scripts/update_metals.py, whose
update functions are run here with this page's lists and files.

Usage:
    python scripts/update_agri.py                # refresh the last days
    python scripts/update_agri.py --full         # rebuild the full history
"""
import datetime as dt
import io
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_metals as um  # noqa: E402

OUT_FILE = Path(__file__).resolve().parent.parent / "docs" / "data" / "agri.json"
CURVE_FILE = OUT_FILE.parent / "agri_curves.json"
CN_OIL_VAT = 0.09   # China: 9% VAT on edible vegetable oils (13% on most other goods)

IMF = "IMF Primary Commodity Prices (monthly average)"
WB = "World Bank Pink Sheet (monthly average)"

SERIES = [
    # ---- coffee (US cents per pound)
    dict(key="coffee_arabica", group="coffee", label="Arabica (IMF monthly)", unit="USc/lb", source="fred",
         id="PCOFFOTMUSDM", freq="monthly", expect=(30, 1500),
         desc=f"Coffee, other mild arabica, ex-dock New York; {IMF}"),
    dict(key="coffee_robusta", group="coffee", label="Robusta (IMF monthly)", unit="USc/lb", source="fred",
         id="PCOFFROBUSDM", freq="monthly", expect=(15, 1000),
         desc=f"Coffee, robusta, ex-dock New York; {IMF}"),
    # ---- cocoa
    dict(key="cocoa", group="cocoa", label="Cocoa (IMF monthly)", unit="USD/t", source="fred",
         id="PCOCOUSDM", freq="monthly", expect=(500, 25000),
         desc=f"Cocoa beans, average of the ICE New York and London futures; {IMF}"),
    # ---- palm oil
    dict(key="fcpo", group="palm", label="Bursa Malaysia crude palm oil", unit="MYR/t", source="sina_global",
         id="FCPO", tz="Asia/Kuala_Lumpur", settled_hour=19, expect=(1000, 12000),
         desc="Bursa Malaysia Derivatives crude palm oil futures (FCPO), continuous contract, daily close"),
    dict(key="dce_p", group="palm", label="DCE palm olein", unit="CNY/t", source="sina", id="P0", vat=CN_OIL_VAT,
         expect=(2000, 30000),
         desc="Dalian Commodity Exchange RBD palm olein, main contract, settlement price incl. 9% VAT"),
    dict(key="imf_palm", group="palm", label="Palm oil (IMF monthly)", unit="USD/t", source="fred",
         id="PPOILUSDM", freq="monthly", expect=(100, 4000),
         desc=f"Palm oil, Malaysia, CIF Rotterdam; {IMF}"),
    # ---- soybean oil
    dict(key="cbot_bo", group="soy", label="CBOT soybean oil", unit="USc/lb", source="sina_global",
         id="BO", tz="America/Chicago", settled_hour=15, expect=(10, 200),
         desc="CBOT soybean oil futures, continuous contract, daily close, US cents per pound"),
    dict(key="dce_y", group="soy", label="DCE soybean oil", unit="CNY/t", source="sina", id="Y0", vat=CN_OIL_VAT,
         expect=(2000, 30000),
         desc="Dalian Commodity Exchange soybean oil, main contract, settlement price incl. 9% VAT"),
    dict(key="imf_soy", group="soy", label="Soybean oil (IMF monthly)", unit="USD/t", source="fred",
         id="PSOILUSDM", freq="monthly", expect=(200, 4000),
         desc=f"Soybean oil, Chicago futures; {IMF}"),
    # ---- other vegetable oils
    dict(key="zce_oi", group="oils", label="ZCE rapeseed oil", unit="CNY/t", source="sina", id="OI0", vat=CN_OIL_VAT,
         expect=(2000, 30000),
         desc="Zhengzhou Commodity Exchange rapeseed oil, main contract, settlement price incl. 9% VAT"),
    dict(key="imf_rapeseed", group="oils", label="Rapeseed oil (IMF monthly)", unit="USD/t", source="fred",
         id="PROILUSDM", freq="monthly", expect=(200, 4000),
         desc=f"Rapeseed oil, crude, fob Rotterdam; {IMF}"),
    dict(key="imf_sunflower", group="oils", label="Sunflower oil (IMF monthly)", unit="USD/t", source="fred",
         id="PSUNOUSDM", freq="monthly", expect=(200, 4000),
         desc=f"Sunflower oil, US export price from Gulf of Mexico; {IMF}"),
    dict(key="imf_olive", group="oils", label="Olive oil (IMF monthly)", unit="USD/t", source="fred",
         id="POLVOILUSDM", freq="monthly", expect=(1000, 20000),
         desc=f"Olive oil, extra virgin, ex-tanker price UK; {IMF}"),
    dict(key="wb_coconut", group="oils", label="Coconut oil (World Bank monthly)", unit="USD/t", source="worldbank",
         id="Coconut oil", freq="monthly", expect=(200, 5000),
         desc=f"Coconut oil, crude, CIF Rotterdam; {WB}"),
    dict(key="wb_groundnut", group="oils", label="Groundnut oil (World Bank monthly)", unit="USD/t", source="worldbank",
         id="Groundnut oil", freq="monthly", expect=(400, 6000),
         desc=f"Groundnut (peanut) oil, any origin, CIF Rotterdam; {WB}"),
]

CURVES = [
    dict(key="dce_p", group="palm", label="DCE palm olein", unit="CNY/t", source="sina", root="P", vat=CN_OIL_VAT,
         expect=(2000, 30000), monthly=13, dec_years=0, desc="DCE palm olein futures (P), settlement prices incl. 9% VAT"),
    dict(key="dce_y", group="soy", label="DCE soybean oil", unit="CNY/t", source="sina", root="Y", vat=CN_OIL_VAT,
         expect=(2000, 30000), monthly=13, dec_years=0, desc="DCE soybean oil futures (Y), settlement prices incl. 9% VAT"),
    dict(key="zce_oi", group="oils", label="ZCE rapeseed oil", unit="CNY/t", source="sina", root="OI", vat=CN_OIL_VAT,
         expect=(2000, 30000), monthly=13, dec_years=0, desc="ZCE rapeseed oil futures (OI), settlement prices incl. 9% VAT"),
]

# ---------------------------------------------------------------- World Bank Pink Sheet

WB_PAGE = "https://www.worldbank.org/en/research/commodity-markets"
WB_HOST = "worldbank.org"
# used when the link cannot be read from the page; the folder name changes about once a year
WB_FALLBACK = ("https://thedocs.worldbank.org/en/doc/74e8be41ceb20fa0da750cda2f6b9e4e-0050012026/"
               "related/CMO-Historical-Data-Monthly.xlsx")
_wb_cache = {}


def wb_link():
    try:
        page = um.get_text(WB_PAGE, host=WB_HOST)
        m = re.search(r'https://thedocs\.worldbank\.org/[^"\'\s]*CMO-Historical-Data-Monthly\.xlsx', page)
        if m:
            return m.group(0)
        print("::warning::World Bank: link to the monthly data not found on the page - using the stored link")
    except Exception as e:  # noqa: BLE001
        print(f"::warning::World Bank page: {e} - using the stored link")
    return WB_FALLBACK


def parse_pink_sheet(xlsx_bytes):
    """CMO-Historical-Data-Monthly.xlsx -> {column name: {YYYY-MM-01: value}}.
    The sheet "Monthly Prices" has a row of commodity names, a row of units below it and then
    one row per month with the date as text like 2026M10 in the first column."""
    import openpyxl  # only needed here
    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), read_only=True, data_only=True)
    ws = wb["Monthly Prices"] if "Monthly Prices" in wb.sheetnames else wb.worksheets[1]
    names, out = None, {}
    for row in ws.iter_rows(values_only=True):
        cells = list(row)
        if names is None:
            if any(isinstance(c, str) and c.strip().lower().startswith("palm oil") for c in cells):
                names = [re.sub(r"[\s*]+$", "", c.strip()) if isinstance(c, str) else None for c in cells]
            continue
        m = re.fullmatch(r"(\d{4})M(\d{2})", str(cells[0] or "").strip())
        if not m:
            continue
        day = f"{m.group(1)}-{m.group(2)}-01"
        for name, v in zip(names, cells):
            if name and isinstance(v, (int, float)):
                out.setdefault(name, {})[day] = round(float(v), 4)
    if not names:
        raise um.UnexpectedResponse("World Bank file: header row with the commodity names not found")
    return out


def fetch_worldbank(spec):
    if "data" not in _wb_cache:
        import urllib.request
        url = wb_link()
        req = urllib.request.Request(url, headers={"User-Agent": um.og.UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            _wb_cache["data"] = parse_pink_sheet(r.read())
    cols = _wb_cache["data"]
    want = spec["id"].lower()
    for name, series in cols.items():
        if name.lower() == want or name.lower().startswith(want + ","):
            return series
    raise um.UnexpectedResponse(f"World Bank file has no column '{spec['id']}'")


# ---------------------------------------------------------------- ECB rates incl. MYR

FX_KEYS = ("EURUSD", "CNYUSD", "MYRUSD")
ECB_URL = ("https://data-api.ecb.europa.eu/service/data/EXR/D.USD+CNY+MYR.EUR.SP00.A"
           "?format=csvdata&detail=dataonly&startPeriod={start}")


def parse_ecb(text):
    """ECB CSV -> {"EURUSD": USD per EUR, "CNYUSD": USD per CNY, "MYRUSD": USD per MYR}."""
    lines = text.strip().splitlines()
    if not lines or not lines[0].startswith("KEY,"):
        raise um.UnexpectedResponse("ECB returned an unexpected page: " + text[:80].replace("\n", " "))
    head = lines[0].split(",")
    i_ccy, i_day, i_val = head.index("CURRENCY"), head.index("TIME_PERIOD"), head.index("OBS_VALUE")
    per_eur = {"USD": {}, "CNY": {}, "MYR": {}}
    for line in lines[1:]:
        f = line.split(",")
        v = um._num(f[i_val]) if len(f) > i_val else None
        if v and f[i_ccy] in per_eur:
            per_eur[f[i_ccy]][f[i_day]] = v
    usd = per_eur["USD"]
    out = {"EURUSD": {d: round(v, 6) for d, v in usd.items()}}
    for c in ("CNY", "MYR"):
        out[f"{c}USD"] = {d: round(usd[d] / v, 6) for d, v in per_eur[c].items() if d in usd}
    return out


def fetch_ecb(start):
    return parse_ecb(um.get_text(ECB_URL.format(start=start.isoformat()), host=um.ECB_HOST))


def main():
    # run the metals update functions with this page's lists and files
    um.SERIES, um.CURVES = SERIES, CURVES
    um.OUT_FILE, um.CURVE_FILE = OUT_FILE, CURVE_FILE
    um.FX_KEYS, um.fetch_ecb = FX_KEYS, fetch_ecb
    um.EXTRA_SOURCES["worldbank"] = fetch_worldbank
    um.main()


if __name__ == "__main__":
    main()
