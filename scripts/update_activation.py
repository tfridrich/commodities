"""
Contracted and activated balancing reserves in Germany and Austria, from the ENTSO-E
Transparency Platform:

  - contracted FCR and aFRR capacity, MW (article 17.1.b, documentType A81, businessType B95,
    processType A52 FCR / A51 aFRR)
  - Austria: activated aFRR energy, up and down (article 17.1.e "activated balancing energy",
    documentType A83, businessType A96)

and from Netztransparenz (WebAPI of the four German TSOs, needs NTP_CLIENT_ID / NTP_CLIENT_SECRET):

  - Germany: activated aFRR, positive and negative, per quarter-hour (NrvSaldo/AktivierteSRL)
  - Germany: activated FCR, k x delta f (NrvSaldo/PRL)

Germany publishes the contracted capacity per TSO control area (50Hertz, Amprion, TenneT,
TransnetBW); the four areas are added up. Austria is the APG control area.

Writes docs/data/activation.json for the "FCR and aFRR" tab of the power page:
  - per delivery day: contracted FCR (MW), contracted aFRR up/down (MW), activated aFRR up/down
    (MWh), highest quarter-hour of activated aFRR up/down (MW), and, if ever published, activated
    FCR (MWh)
  - the quarter-hours of the last 14 days (contracted and activated aFRR, MW)

The first run builds the history from 2022-07 (at most MAX_NEW_MONTHS months per run, newest
first); later runs refresh the last months. Needs ENTSOE_API_KEY.

Usage:
    python scripts/update_activation.py                 # refresh, and continue the history
    python scripts/update_activation.py --since 2025-01 # rebuild from a month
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
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download helpers)

UTC = dt.timezone.utc
OUT_FILE = tb.DATA_DIR / "activation.json"
FIRST_MONTH = dt.date(2022, 7, 1)
REFRESH_MONTHS = 2
MAX_NEW_MONTHS = 12
RECENT_DAYS = 14
AREAS = {"DE_LU": tb.CONTROL_AREAS["DE_LU"], "AT": tb.CONTROL_AREAS["AT"]}
NTP_TOKEN_URL = "https://identity.netztransparenz.de/users/connect/token"
NTP_API = "https://ds.netztransparenz.de/api/v1/data"
A83_VARIANTS = [{"businessType": "A96"}, {"businessType": "A96", "processType": "A16"}]
COLUMNS = ["date", "fcr_cap", "afrr_cap_up", "afrr_cap_down", "afrr_act_up", "afrr_act_down",
           "afrr_max_up", "afrr_max_down", "fcr_act"]
T0 = time.time()
# stop fetching older history after this many minutes (the newest months always come first),
# so a slow ENTSO-E day never holds up the whole site update; the rest follows in the next runs
TIME_BUDGET_MIN = float(os.environ.get("TIME_BUDGET_MIN", "20"))


def log(msg):
    print(f"[{time.time() - T0:6.0f} s] {msg}", flush=True)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


def fetch(token, params):
    """One ENTSO-E request. A rejected request (HTTP 400) is not retried; its reason is returned."""
    url = tb.API_URL + "?" + urllib.parse.urlencode({"securityToken": token, **params})
    for attempt in range(2):
        try:
            with urllib.request.urlopen(url, timeout=60) as r:
                return r.read(), None
        except urllib.error.HTTPError as e:
            body = e.read()
            if e.code == 401:
                sys.exit("ENTSO-E rejected the API key (HTTP 401).")
            if e.code == 400:
                reason = body.decode("utf-8", "replace")
                if "<text>" in reason:
                    reason = reason.split("<text>", 1)[1].split("</text>", 1)[0]
                return (body if "No matching data" in reason else None), reason.strip()[:300]
            err = f"HTTP {e.code}"
        except Exception as e:  # noqa: BLE001
            err = str(e)
        time.sleep(4)
    return None, err


def summed(xml, value_tag="quantity", keep=lambda find: True):
    """{direction: {utc quarter-hour: MW}}, summing all time series of the document.

    ENTSO-E sends one series per direction and, for some operators, per kind of unit (generation,
    load, mixed); they add up. Values are average MW over their resolution, spread over the
    quarter-hours they cover. A quantity in MWh is turned into average MW.
    """
    out = defaultdict(lambda: defaultdict(float))
    if not xml:
        return out
    for root in tb.xml_roots(xml):
        ns = root.tag.split("}")[0] + "}" if root.tag.startswith("{") else ""
        if root.tag.endswith("Acknowledgement_MarketDocument"):
            continue
        for ts in root.iter(f"{ns}TimeSeries"):
            find = lambda tag, ts=ts: (lambda el: el.text.strip() if el is not None and el.text else None)(ts.find(f"{ns}{tag}"))
            if not keep(find):
                continue
            seq = find("classificationSequence_AttributeInstanceComponent.position")
            if seq and seq != "1":          # alternative versions of the same series
                continue
            direction = find("flowDirection.direction") or "A03"
            unit = (find("quantity_Measure_Unit.name") or "MAW").upper()
            for period in ts.iter(f"{ns}Period"):
                start = tb.iso_to_utc(period.find(f"{ns}timeInterval/{ns}start").text)
                end_el = period.find(f"{ns}timeInterval/{ns}end")
                step = tb.RESOLUTION_MIN.get(period.find(f"{ns}resolution").text.strip())
                if not step or end_el is None:
                    continue
                n = int((tb.iso_to_utc(end_el.text) - start).total_seconds() // (step * 60))
                pts = {}
                for pt in period.iter(f"{ns}Point"):
                    v = pt.find(f"{ns}{value_tag}")
                    if v is not None and v.text:
                        pts[int(pt.find(f"{ns}position").text)] = float(v.text)
                if not pts:
                    continue
                last = None
                for pos in range(1, n + 1):
                    # curve type A03: a position that is not listed repeats the previous value
                    val = pts.get(pos, last)
                    last = val
                    if val is None:
                        continue
                    if unit == "MWH":
                        val = val * 60 / step
                    t0 = start + dt.timedelta(minutes=step * (pos - 1))
                    for q in range(max(1, step // 15)):
                        out[direction][t0 + dt.timedelta(minutes=15 * q)] += val
    return out


def window(first, last):
    s, e = tb.day_bounds_utc(first, last)
    return {"periodStart": s.strftime("%Y%m%d%H%M"), "periodEnd": e.strftime("%Y%m%d%H%M")}


def ntp_token():
    cid, secret = os.environ.get("NTP_CLIENT_ID"), os.environ.get("NTP_CLIENT_SECRET")
    if not (cid and secret):
        print("::notice::No NTP_CLIENT_ID / NTP_CLIENT_SECRET - activated aFRR and FCR for Germany not updated.")
        return None
    data = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": secret}).encode()
    try:
        with urllib.request.urlopen(NTP_TOKEN_URL, data, timeout=60) as r:
            return json.loads(r.read())["access_token"]
    except Exception as e:  # noqa: BLE001
        print(f"::warning::Netztransparenz login failed: {e}")
        return None


def de_number(x):
    x = (x or "").strip()
    if not x:
        return None
    if "," in x:
        x = x.replace(".", "").replace(",", ".")
    try:
        return float(x)
    except ValueError:
        return None


def ntp_series(ntp, product, first, last):
    """Netztransparenz NrvSaldo/{product}: {"pos": {utc quarter-hour: MW}, "neg": {...}} for Germany.

    Tries the quality-checked values first and the operational ones for recent days."""
    s, e = tb.day_bounds_utc(first, last)
    out = {"pos": {}, "neg": {}}
    for kind in ("Qualitaetsgesichert", "Betrieblich"):
        url = f"{NTP_API}/NrvSaldo/{product}/{kind}/{s:%Y-%m-%dT%H:%M:%S}/{e:%Y-%m-%dT%H:%M:%S}"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {ntp}"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                text = r.read().decode("utf-8-sig", "replace")
        except Exception as ex:  # noqa: BLE001
            log(f"    Netztransparenz {product}/{kind}: {ex}")
            continue
        lines = [l for l in text.splitlines() if l.strip()]
        if len(lines) < 2:
            continue
        head = [h.strip() for h in lines[0].split(";")]
        low = [h.lower() for h in head]
        def col(*words):
            for i, h in enumerate(low):
                if "deutschland" in h and all(w in h for w in words):
                    return i
            return None
        ip, ineg, itot = col("positiv"), col("negativ"), col()
        try:
            idate, ifrom, itz = low.index("datum"), low.index("von"), low.index("zeitzone")
        except ValueError:
            log(f"    Netztransparenz {product}/{kind}: unexpected columns {head[:12]}")
            continue
        n = 0
        for l in lines[1:]:
            c = l.split(";")
            try:
                t = dt.datetime.strptime(f"{c[idate].strip()} {c[ifrom].strip()}", "%d.%m.%Y %H:%M")
            except (ValueError, IndexError):
                continue
            tz = c[itz].strip().upper() if itz < len(c) else "UTC"
            t = t.replace(tzinfo=UTC) if tz == "UTC" else t.replace(tzinfo=tb.MARKET_TZ).astimezone(UTC)
            if ip is not None and ineg is not None:
                vp, vn = de_number(c[ip]), de_number(c[ineg])
            else:
                v = de_number(c[itot]) if itot is not None else None
                vp, vn = (max(v, 0), max(-v, 0)) if v is not None else (None, None)
            if vp is not None and t not in out["pos"]:
                out["pos"][t] = abs(vp)
                n += 1
            if vn is not None and t not in out["neg"]:
                out["neg"][t] = abs(vn)
        if n == 0:
            log(f"    Netztransparenz {product}/{kind}: no values (columns {head[:12]})")
    return out


A83_OK = {}   # zone -> working parameter variant (or False)


def a83(token, zone, w):
    """Activated aFRR from ENTSO-E (A83), summed over the zone's control areas."""
    res = {"act_up": defaultdict(float), "act_down": defaultdict(float)}
    if A83_OK.get(zone) is False:
        return res, 0
    variants = [A83_OK[zone]] if A83_OK.get(zone) else A83_VARIANTS
    found = 0
    for var in variants:
        reasons = []
        for area in AREAS[zone]:
            xml, why = fetch(token, {"documentType": "A83", "controlArea_Domain": area, **var, **w})
            if why and xml is None:
                reasons.append(why)
                continue
            for d, slots in summed(xml, keep=lambda find: find("businessType") in (None, "A96")).items():
                k = {"A01": "act_up", "A02": "act_down"}.get(d)
                if k:
                    for t, v in slots.items():
                        res[k][t] += abs(v)
                    found += 1
        if found or not reasons:
            A83_OK[zone] = var
            return res, found
        log(f"    ENTSO-E A83 {var} rejected for {zone}: {reasons[0]}")
    A83_OK[zone] = False
    log(f"    activated aFRR from ENTSO-E is not available for {zone}; skipped for this run")
    return res, 0


def fetch_month(token, ntp, zone, first, last):
    """Quarter-hour MW: contracted FCR, contracted aFRR up/down, activated aFRR up/down, activated FCR."""
    res = {k: defaultdict(float) for k in ("fcr_cap", "cap_up", "cap_down", "act_up", "act_down", "fcr_act")}
    got = defaultdict(int)
    w = window(first, last)
    for area in AREAS[zone]:
        # contracted capacity: FCR is symmetric (A03), aFRR up (A01) / down (A02)
        for proc, keys in (("A52", {"A03": "fcr_cap", "A01": "fcr_cap"}), ("A51", {"A01": "cap_up", "A02": "cap_down"})):
            xml, why = fetch(token, {"documentType": "A81", "businessType": "B95", "processType": proc,
                                     "type_MarketAgreement.Type": "A01", "controlArea_Domain": area, **w})
            if xml is None and why:
                log(f"    A81 {proc} {area}: {why}")
            for d, slots in summed(xml).items():
                if d in keys:
                    for t, v in slots.items():
                        res[keys[d]][t] += v
                    got[keys[d]] += 1
            time.sleep(0.2)
    if zone == "DE_LU" and ntp:
        srl = ntp_series(ntp, "AktivierteSRL", first, last)
        for k, src in (("act_up", "pos"), ("act_down", "neg")):
            res[k].update(srl[src])
            if srl[src]:
                got[k] += 1
        prl = ntp_series(ntp, "PRL", first, last)
        for t in set(prl["pos"]) | set(prl["neg"]):
            res["fcr_act"][t] = prl["pos"].get(t, 0) + prl["neg"].get(t, 0)
        if prl["pos"] or prl["neg"]:
            got["fcr_act"] += 1
    elif zone == "AT":
        act, n = a83(token, zone, w)
        for k in act:
            res[k].update(act[k])
            if n and act[k]:
                got[k] += 1
    return res, got


def to_days(res, first, last):
    by_day = defaultdict(lambda: defaultdict(list))
    for k, slots in res.items():
        for t, v in slots.items():
            d = t.astimezone(tb.MARKET_TZ).date()
            if first <= d <= last:
                by_day[d][k].append(v)
    rows = {}
    for d, v in by_day.items():
        if len(v.get("cap_up", [])) < 88 and len(v.get("act_up", [])) < 88:
            continue                        # incomplete day
        mean = lambda k: round(sum(v[k]) / len(v[k]), 1) if v.get(k) else None
        energy = lambda k: round(sum(v[k]) / 4, 1) if len(v.get(k, [])) >= 88 else None   # MWh
        peak = lambda k: round(max(v[k]), 1) if v.get(k) else None
        rows[d.isoformat()] = [mean("fcr_cap"), mean("cap_up"), mean("cap_down"), energy("act_up"), energy("act_down"),
                               peak("act_up"), peak("act_down"), energy("fcr_act")]
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", help="rebuild from this month (YYYY-MM)")
    args = ap.parse_args()
    token = os.environ.get("ENTSOE_API_KEY")
    if not token:
        print("::warning::No ENTSOE_API_KEY - activation data not updated.")
        return
    old = json.loads(OUT_FILE.read_text()) if OUT_FILE.exists() else {}
    ntp = ntp_token()
    today = dt.datetime.now(UTC).astimezone(tb.MARKET_TZ).date()
    this_month = today.replace(day=1)
    out = {"updated": dt.datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "columns": COLUMNS,
           "markets": {}, "months_done": {}, "tries": {}, "recent": {}}
    for zone in AREAS:
        days = {r[0]: r[1:] for r in (old.get("markets") or {}).get(zone, [])}
        done = set((old.get("months_done") or {}).get(zone, []))
        tries = dict((old.get("tries") or {}).get(zone, {}))   # runs without activated aFRR, per month
        months, m = [], FIRST_MONTH
        while m <= this_month:
            months.append(m)
            m = add_months(m, 1)
        if args.since:
            todo = [m for m in months if m >= dt.date.fromisoformat(args.since + "-01")]
        else:
            refresh = [m for m in months if m >= add_months(this_month, -REFRESH_MONTHS)]
            missing = sorted((m for m in months if m not in refresh and m.strftime("%Y-%m") not in done), reverse=True)
            todo = refresh + missing[:MAX_NEW_MONTHS]
            if len(missing) > MAX_NEW_MONTHS:
                log(f"{zone}: {len(missing) - MAX_NEW_MONTHS} older months left for the next runs")
        todo = sorted(set(todo), reverse=True)
        recent, recent_from = {}, today - dt.timedelta(days=RECENT_DAYS)
        for i, m in enumerate(todo, 1):
            if m < add_months(this_month, -REFRESH_MONTHS) and time.time() - T0 > TIME_BUDGET_MIN * 60 * (1 if zone == "AT" else 0.8):
                log(f"{zone}: time budget of {TIME_BUDGET_MIN:.0f} min reached - older months follow in the next runs")
                break
            last = min(add_months(m, 1) - dt.timedelta(days=1), today)
            try:
                res, got = fetch_month(token, ntp, zone, m, last)
            except Exception as e:  # noqa: BLE001 - keep the other months going
                print(f"::warning::{zone} {m:%Y-%m}: {e}")
                continue
            rows = to_days(res, m, last)
            days.update(rows)
            mk = m.strftime("%Y-%m")
            if rows and m < this_month:
                # a month counts as done once activated aFRR was found, or after three runs without it
                tries[mk] = 0 if got.get("act_up") else tries.get(mk, 0) + 1
                if got.get("act_up") or tries[mk] >= 3:
                    done.add(mk)
            for t in res["act_up"].keys() | res["cap_up"].keys():
                if t.astimezone(tb.MARKET_TZ).date() >= recent_from:
                    recent[t] = [res[k].get(t) for k in ("cap_up", "cap_down", "act_up", "act_down")]
            log(f"{zone} {m:%Y-%m}: {len(rows)} days; series found: "
                f"{', '.join(f'{k} {n}' for k, n in sorted(got.items())) or 'none'} ({i}/{len(todo)})")
        out["markets"][zone] = [[d, *v] for d, v in sorted(days.items())]
        out["months_done"][zone] = sorted(done)
        out["tries"][zone] = {k: v for k, v in tries.items() if v and k not in done}
        if recent:
            ts = sorted(recent)
            t0 = ts[0]
            n = int((ts[-1] - t0).total_seconds() // 900) + 1
            arr = {k: [None] * n for k in ("cap_up", "cap_down", "act_up", "act_down")}
            for t in ts:
                j = int((t - t0).total_seconds() // 900)
                for k, v in zip(arr, recent[t]):
                    arr[k][j] = None if v is None else round(v, 1)
            out["recent"][zone] = {"start": t0.strftime("%Y-%m-%dT%H:%MZ"), "minutes": 15, **arr}
        elif (old.get("recent") or {}).get(zone):
            out["recent"][zone] = old["recent"][zone]
        log(f"{zone}: {len(days)} days in total, latest {max(days) if days else '-'}")
    OUT_FILE.write_text(json.dumps(out, separators=(",", ":")))
    log(f"Wrote {OUT_FILE} ({OUT_FILE.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
