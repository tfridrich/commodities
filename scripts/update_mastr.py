"""
Battery storage plants of 2 MW and more in Germany, from the Marktstammdatenregister (MaStR) of the
Bundesnetzagentur: which plants went into operation in each month, and which were newly registered
as planned, with power (MW), usable storage capacity (MWh), operator, and location.

Source: the MaStR full data export (Gesamtdatenexport), published daily by the Bundesnetzagentur
under the Datenlizenz Deutschland - Namensnennung - Version 2.0 (www.govdata.de/dl-de/by-2-0).
It is downloaded and read with the open-mastr package (Reiner Lemoine Institut), which turns the
register's code numbers into text. Only the tables for storage units, storage plants and market
actors (for the operator's company name) are read.

Co-location: every unit belongs to a "Lokation", and every Lokation to one or more grid connection
points (Netzanschlusspunkte). A battery plant counts as co-located when generation units are
registered at the same Lokation or at a Lokation with the same grid connection point (a grid
connection point shared by more than MAX_LOCATIONS_PER_NAP locations is a substation and is ignored): wind,
biomass, hydro and conventional units are recognised from their tables; any other generation unit
is solar (by elimination: the large solar table is not downloaded). A battery at the same grid
connection as a consumption site (an industrial or commercial customer) is marked as such. A
DC-coupled battery, or one registered together with a solar unit, is co-located with solar.

Map positions are the coordinates registered for the unit; where none are published, the centre of
the postcode area (GeoNames postal codes, CC BY 4.0) is used and the position is marked as approximate.

A storage plant (MaStR "Stromspeicheranlage", SSE...) can consist of several units (inverter
blocks); the units are added up per plant, and the 2 MW threshold applies to the plant. Pumped
storage and other non-battery technologies are left out.

Writes docs/data/mastr_storage.json. Runs weekly in .github/workflows/update-mastr.yml.
"""
import datetime as dt
import json
import re
import sys
import io
import time
import urllib.request
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "mastr_storage.json"
MIN_MW = 2.0
# a grid connection point shared by more locations than this is a substation busbar or a large
# connection serving many plants, not a joint connection of one site; sharing it is not co-location
MAX_LOCATIONS_PER_NAP = 3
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


def colocation(engine, units, storage_ids):
    """{storage unit number: set of kinds ('pv', 'wind', 'other', 'consumer')} for the given units."""
    import pandas as pd
    t0 = time.time()
    others = {}
    for table_name, kind in (("wind_extended", "wind"), ("biomass_extended", "other"), ("hydro_extended", "other"),
                             ("combustion_extended", "other"), ("gsgk_extended", "other"), ("nuclear_extended", "other")):
        try:
            for r in pd.read_sql(f'SELECT "EinheitMastrNummer" AS u FROM "{table_name}"', engine).itertuples():
                others[str(r.u)] = kind
        except Exception as e:  # noqa: BLE001
            log(f"  {table_name} not read: {e}")
    log(f"  {len(others):,} wind, biomass, hydro and conventional units")
    want_locs = set(units["loc"].dropna().astype(str)) if "loc" in units else set()
    if not want_locs:
        log("  no Lokation numbers on the storage units - co-location not determined")
        return {}
    try:
        cols = list(pd.read_sql('SELECT * FROM "locations" LIMIT 1', engine).columns)
    except Exception as e:  # noqa: BLE001
        log(f"  locations table not read: {e}")
        return {}
    c_id, c_units = pick(cols, "MastrNummer"), pick(cols, "VerknuepfteEinheitenMaStRNummern")
    c_nap, c_type = pick(cols, "NetzanschlusspunkteMaStRNummern"), pick(cols, "Lokationtyp")
    split = lambda v: [x.strip() for x in str(v or "").replace(";", ",").split(",") if x.strip() and x.strip() != "None"]
    q = f'SELECT "{c_id}" AS id, "{c_units}" AS units' + (f', "{c_nap}" AS naps' if c_nap else "") + \
        (f', "{c_type}" AS typ' if c_type else "") + ' FROM "locations"'
    # pass 1: the grid connection points of the batteries' locations
    loc_units, loc_naps, loc_type = {}, {}, {}
    for chunk in pd.read_sql(q, engine, chunksize=200_000):
        for r in chunk.itertuples():
            if str(r.id) in want_locs:
                loc_units[str(r.id)] = split(r.units)
                loc_naps[str(r.id)] = split(getattr(r, "naps", ""))
    naps = {n for ns in loc_naps.values() for n in ns}
    # pass 2: every location at those grid connection points
    nap_units = defaultdict(list)
    if naps:
        for chunk in pd.read_sql(q, engine, chunksize=200_000):
            for r in chunk.itertuples():
                ns = [n for n in split(getattr(r, "naps", "")) if n in naps]
                if ns:
                    consumer = "verbrauch" in str(getattr(r, "typ", "")).lower()
                    for n in ns:
                        nap_units[n].append(("consumer" if consumer else None, split(r.units)))
    crowded = {n for n, g in nap_units.items() if len(g) > MAX_LOCATIONS_PER_NAP}
    if crowded:
        log(f"  {len(crowded):,} grid connection points with more than {MAX_LOCATIONS_PER_NAP} locations ignored (substation level)")
    out = {}
    for u in units.itertuples():
        loc = text(u.loc)
        if not loc or loc not in loc_units:
            continue
        kinds = set()
        groups = [(None, loc_units[loc])] + [g for n in loc_naps.get(loc, []) if n not in crowded for g in nap_units.get(n, [])]
        for tag, us in groups:
            for x in us:
                if x in storage_ids:
                    continue
                kinds.add(tag or others.get(x, "pv"))
        out[text(u.unit)] = kinds
    log(f"  co-location checked for {len(out):,} units at {len(loc_units):,} locations and {len(naps):,} grid connection points "
        f"({time.time() - t0:.0f} s)")
    return out


def coloc_label(kinds):
    gen = kinds & {"pv", "wind", "other"}
    if gen == {"pv"}:
        return "pv"
    if gen == {"wind"}:
        return "wind"
    if gen == {"pv", "wind"}:
        return "pv+wind"
    if gen:
        return "other"
    if "consumer" in kinds:
        return "consumer"
    return "standalone"


def postcode_centres():
    """{postcode: (lat, lon)} from GeoNames (CC BY 4.0); empty if the download fails."""
    try:
        req = urllib.request.Request("https://download.geonames.org/export/zip/DE.zip",
                                     headers={"User-Agent": "commodities-site (GitHub Actions)"})
        with urllib.request.urlopen(req, timeout=120) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        acc = defaultdict(list)
        for line in z.read("DE.txt").decode("utf-8").splitlines():
            c = line.split("\t")
            if len(c) > 10 and c[9] and c[10]:
                acc[c[1]].append((float(c[9]), float(c[10])))
        return {k: (sum(a for a, _ in v) / len(v), sum(b for _, b in v) / len(v)) for k, v in acc.items()}
    except Exception as e:  # noqa: BLE001
        log(f"  postcode centres not available: {e}")
        return {}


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
            db.download(data=["storage", "market", "location", "wind", "biomass", "hydro", "combustion",
                              "gsgk", "nuclear"], date=d)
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
        "lat": ["Breitengrad"], "lon": ["Laengengrad"], "loc": ["LokationMaStRNummer", "LokationMastrNummer"],
        "acdc": ["AcDcKoppelung"], "eeg": ["EegMaStRNummer", "EegMastrNummer"],
        "solar_unit": ["GemeinsamRegistrierteSolareinheitMastrNummer"]})
    storage_ids = set(units["unit"].dropna().astype(str))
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

    coloc = colocation(eng, units, storage_ids)
    coords = postcode_centres()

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
        lat = next((num(u.lat) for u in us if num(u.lat)), None) if "lat" in units else None
        lon = next((num(u.lon) for u in us if num(u.lon)), None) if "lon" in units else None
        approx = False
        if not (lat and lon and 47 < lat < 55.2 and 5.5 < lon < 15.5):
            lat, lon = coords.get(text(first.plz), (None, None))
            approx = lat is not None
        kinds = set()
        for u in us:
            kinds |= coloc.get(text(u.unit), set())
            if "acdc" in units and "DC" in str(u.acdc or "").upper():
                kinds.add("pv")
            if "solar_unit" in units and text(u.solar_unit):
                kinds.add("pv")
        out_plants.append({
            "id": pid, "name": name, "company": company.get(text(first.operator)) or None,
            "town": text(first.town), "plz": text(first.plz), "municipality": text(first.municipality),
            "district": text(first.district), "state": BUNDESLAND.get(state, state),
            "mw": mw, "mwh": round(kwh[pid] / 1000, 3) if kwh.get(pid) else None, "units": len(us),
            "status": STATUS_EN.get(status, status), "commissioned": com[0] if com else None,
            "planned": pla[0] if pla else None, "registered": reg[0] if reg else None,
            "coloc": coloc_label(kinds), "eeg": bool("eeg" in units and any(text(u.eeg) for u in us)),
            "lat": round(lat, 4) if lat else None, "lon": round(lon, 4) if lon else None, "approx": approx,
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
        "coloc": dict(Counter(p["coloc"] for p in out_plants)),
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
