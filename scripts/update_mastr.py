"""
Battery storage plants of 2 MW and more in Germany, from the Marktstammdatenregister (MaStR) of the
Bundesnetzagentur: which plants went into operation in each month, and which were newly registered
as planned, with power (MW), usable storage capacity (MWh), operator, and location.

Source: the MaStR full data export (Gesamtdatenexport), published daily by the Bundesnetzagentur
under the Datenlizenz Deutschland - Namensnennung - Version 2.0 (www.govdata.de/dl-de/by-2-0).
It is downloaded and read with the open-mastr package (Reiner Lemoine Institut), which turns the
register's code numbers into text. Only the tables for storage units, storage plants and market
actors (for the operator's company name) are read.

A storage plant (MaStR "Stromspeicheranlage", SEE...) can consist of several units (inverter
blocks); the units are added up per plant, and the 2 MW threshold applies to the plant. Pumped
storage and other non-battery technologies are left out.

Writes docs/data/mastr_storage.json. Runs weekly in .github/workflows/update-mastr.yml.
"""
import datetime as dt
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "mastr_storage.json"
MIN_MW = 2.0
T0 = time.time()

STATUS = {"31": "In Planung", "35": "In Betrieb", "37": "Vorübergehend stillgelegt", "38": "Endgültig stillgelegt"}
STATUS_EN = {"In Planung": "planned", "In Betrieb": "operating", "Vorübergehend stillgelegt": "temporarily shut down",
             "Endgültig stillgelegt": "decommissioned"}
BUNDESLAND = {"1400": "Brandenburg", "1401": "Berlin", "1402": "Baden-Württemberg", "1403": "Bayern",
              "1404": "Bremen", "1405": "Hessen", "1406": "Hamburg", "1407": "Mecklenburg-Vorpommern",
              "1408": "Niedersachsen", "1409": "Nordrhein-Westfalen", "1410": "Rheinland-Pfalz",
              "1411": "Schleswig-Holstein", "1412": "Saarland", "1413": "Sachsen", "1414": "Sachsen-Anhalt",
              "1415": "Thüringen", "1416": "Ausschließliche Wirtschaftszone"}


def log(msg):
    print(f"[{time.time() - T0:6.0f} s] {msg}", flush=True)


def pick(cols, *names):
    """The first of names that is a column (case-insensitive), else None."""
    low = {c.lower(): c for c in cols}
    for n in names:
        if n.lower() in low:
            return low[n.lower()]
    return None


def text(v):
    if v is None:
        return None
    s = str(v).strip()
    return None if s in ("", "nan", "None", "NaT") else s


def num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f


def day(v):
    s = text(v)
    return s[:10] if s and re.match(r"\d{4}-\d{2}-\d{2}", s) else None


def table(engine, name, wanted):
    """Read the columns of `wanted` (lists of alternative names) that exist in table `name`."""
    import pandas as pd
    cols = list(pd.read_sql(f'SELECT * FROM "{name}" LIMIT 1', engine).columns)
    found = {k: pick(cols, *alts) for k, alts in wanted.items()}
    missing = [k for k, c in found.items() if c is None]
    if missing:
        log(f"  {name}: no column for {missing}; columns are {cols}")
    sel = ", ".join(f'"{c}" AS "{k}"' for k, c in found.items() if c)
    return pd.read_sql(f'SELECT {sel} FROM "{name}"', engine)


def main():
    try:
        from open_mastr import Mastr
    except ImportError:
        sys.exit("pip install open-mastr")
    db = Mastr()
    log("Downloading the MaStR full export and reading storage units, storage plants and market actors ...")
    # open-mastr downloads only the needed files out of the export; today's export appears in the
    # early morning (German time), so yesterday's is the fallback
    for d in ("today", (dt.date.today() - dt.timedelta(days=1)).strftime("%Y%m%d")):
        try:
            db.download(data=["storage", "market"], date=d)
            break
        except Exception as e:  # noqa: BLE001
            log(f"  export of {d} not available ({e})")
    else:
        sys.exit("No MaStR export could be downloaded.")
    log("Download and parsing done; reading the tables")
    eng = db.engine

    units = table(eng, "storage_extended", {
        "unit": ["EinheitMastrNummer"], "plant": ["SpeMastrNummer"], "name": ["NameStromerzeugungseinheit"],
        "kw": ["Bruttoleistung"], "kw_net": ["Nettonennleistung"], "status": ["EinheitBetriebsstatus"],
        "commissioned": ["Inbetriebnahmedatum"], "planned": ["GeplantesInbetriebnahmedatum"],
        "registered": ["Registrierungsdatum"], "operator": ["AnlagenbetreiberMastrNummer"],
        "town": ["Ort"], "plz": ["Postleitzahl"], "state": ["Bundesland"], "municipality": ["Gemeinde"],
        "district": ["Landkreis"], "tech": ["Technologie"], "battery": ["Batterietechnologie"],
        "lat": ["Breitengrad"], "lon": ["Laengengrad"]})
    log(f"  {len(units):,} storage units in the register")
    plants = table(eng, "storage_units", {"plant": ["MastrNummer"], "kwh": ["NutzbareSpeicherkapazitaet"]})
    kwh = {text(r.plant): num(r.kwh) for r in plants.itertuples()}
    log(f"  {len(plants):,} storage plants")

    # keep battery units of plants that could reach the threshold (saves reading every home battery)
    units["kw"] = units["kw"].map(num)
    if "tech" in units:
        units = units[units["tech"].astype(str).str.contains("Batterie|524", case=False, na=False) | units["tech"].isna()]
    per_plant_kw = units.groupby(units["plant"].fillna(units["unit"]))["kw"].sum()
    big = set(per_plant_kw[per_plant_kw >= MIN_MW * 1000].index)
    units = units[units["plant"].fillna(units["unit"]).isin(big)]
    log(f"  {len(big):,} battery plants of {MIN_MW:g} MW or more ({len(units):,} units)")

    ops = set(units["operator"].dropna().astype(str))
    market = table(eng, "market_actors", {"id": ["MastrNummer"], "company": ["Firmenname"]})
    company = {text(r.id): text(r.company) for r in market.itertuples() if text(r.id) in ops}

    groups = defaultdict(list)
    for r in units.itertuples():
        groups[text(r.plant) or text(r.unit)].append(r)
    out_plants = []
    for pid, us in groups.items():
        st = [STATUS.get(text(u.status), text(u.status)) for u in us]
        cnt = Counter(st)
        status = "In Betrieb" if cnt.get("In Betrieb") else cnt.most_common(1)[0][0]
        live = [u for u, s in zip(us, st) if s != "Endgültig stillgelegt"] or us
        mw = round(sum(num(u.kw) or 0 for u in live) / 1000, 3)
        first = min(us, key=lambda u: day(u.registered) or "9999")
        com = sorted(d for d in (day(u.commissioned) for u in us) if d)
        pla = sorted(d for d in (day(u.planned) for u in us) if d)
        reg = sorted(d for d in (day(u.registered) for u in us) if d)
        name = text(first.name) or pid
        if len(us) > 1:                      # "Speicher Musterstadt Block 3" -> "Speicher Musterstadt"
            name = re.sub(r"[\s_-]*(Block|Einheit|WR|Wechselrichter|Unit|BESS|Inverter|PCS|Strang|Container)?[\s_-]*\d+$", "", name, flags=re.I).strip() or name
        state = text(first.state)
        out_plants.append({
            "id": pid, "name": name, "company": company.get(text(first.operator)) or None,
            "town": text(first.town), "plz": text(first.plz), "municipality": text(first.municipality),
            "district": text(first.district), "state": BUNDESLAND.get(state, state),
            "mw": mw, "mwh": round(kwh[pid] / 1000, 3) if kwh.get(pid) else None, "units": len(us),
            "status": STATUS_EN.get(status, status), "commissioned": com[0] if com else None,
            "planned": pla[0] if pla else None, "registered": reg[0] if reg else None,
        })
    out_plants.sort(key=lambda p: (p["commissioned"] or p["registered"] or "", p["mw"]), reverse=True)

    months = defaultdict(lambda: {"op_n": 0, "op_mw": 0.0, "op_mwh": 0.0, "plan_n": 0, "plan_mw": 0.0, "plan_mwh": 0.0})
    for p in out_plants:
        if p["status"] in ("operating", "temporarily shut down", "decommissioned") and p["commissioned"]:
            m = months[p["commissioned"][:7]]
            m["op_n"] += 1; m["op_mw"] += p["mw"]; m["op_mwh"] += p["mwh"] or 0
        elif p["status"] == "planned" and p["registered"]:
            m = months[p["registered"][:7]]
            m["plan_n"] += 1; m["plan_mw"] += p["mw"]; m["plan_mwh"] += p["mwh"] or 0
    months = {k: {a: round(b, 1) if isinstance(b, float) else b for a, b in v.items()} for k, v in sorted(months.items())}

    op = [p for p in out_plants if p["status"] == "operating"]
    pl = [p for p in out_plants if p["status"] == "planned"]
    out = {
        "updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "export_date": dt.date.today().isoformat(),
        "min_mw": MIN_MW,
        "source": "Bundesnetzagentur, Marktstammdatenregister (Gesamtdatenexport), dl-de/by-2-0",
        "totals": {"operating_n": len(op), "operating_mw": round(sum(p["mw"] for p in op), 1),
                   "operating_mwh": round(sum(p["mwh"] or 0 for p in op), 1),
                   "planned_n": len(pl), "planned_mw": round(sum(p["mw"] for p in pl), 1),
                   "planned_mwh": round(sum(p["mwh"] or 0 for p in pl), 1)},
        "months": months,
        "plants": out_plants,
    }
    if len(out_plants) < 50:
        sys.exit(f"Only {len(out_plants)} plants found - something went wrong; keeping the old file.")
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    t = out["totals"]
    log(f"Wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.2f} MB): {len(out_plants)} plants; "
        f"operating {t['operating_n']} / {t['operating_mw']:.0f} MW / {t['operating_mwh']:.0f} MWh, "
        f"planned {t['planned_n']} / {t['planned_mw']:.0f} MW")


if __name__ == "__main__":
    main()
