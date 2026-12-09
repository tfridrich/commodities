"""
Contracted and activated balancing reserves in Germany and Austria, from the ENTSO-E
Transparency Platform:

  - contracted FCR and aFRR capacity, MW (article 17.1.b, documentType A81, businessType B95,
    processType A52 FCR / A51 aFRR)
  - activated aFRR energy, up and down (article 17.1.e "activated balancing energy",
    documentType A83, businessType A96)

Germany publishes both per TSO control area (50Hertz, Amprion, TenneT, TransnetBW); the four
areas are added up. Austria is the APG control area.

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
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_tb as tb  # noqa: E402  (ENTSO-E download helpers)

UTC = dt.timezone.utc
OUT_FILE = tb.DATA_DIR / "activation.json"
FIRST_MONTH = dt.date(2022, 7, 1)
REFRESH_MONTHS = 2
MAX_NEW_MONTHS = 18
RECENT_DAYS = 14
AREAS = {"DE_LU": tb.CONTROL_AREAS["DE_LU"], "AT": tb.CONTROL_AREAS["AT"]}
COLUMNS = ["date", "fcr_cap", "afrr_cap_up", "afrr_cap_down", "afrr_act_up", "afrr_act_down",
           "afrr_max_up", "afrr_max_down", "fcr_act"]
T0 = time.time()


def log(msg):
    print(f"[{time.time() - T0:6.0f} s] {msg}", flush=True)


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, m + 1, 1)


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
                step = tb.RESOLUTION_MIN.get(period.find(f"{ns}resolution").text.strip())
                if not step:
                    continue
                for pt in period.iter(f"{ns}Point"):
                    v = pt.find(f"{ns}{value_tag}")
                    if v is None or not v.text:
                        continue
                    val = float(v.text)
                    if unit == "MWH":
                        val = val * 60 / step
                    t0 = start + dt.timedelta(minutes=step * (int(pt.find(f"{ns}position").text) - 1))
                    for q in range(max(1, step // 15)):
                        out[direction][t0 + dt.timedelta(minutes=15 * q)] += val
    return out


def window(first, last):
    s, e = tb.day_bounds_utc(first, last)
    return {"periodStart": s.strftime("%Y%m%d%H%M"), "periodEnd": e.strftime("%Y%m%d%H%M")}


def fetch_month(token, zone, first, last):
    """Quarter-hour MW: contracted FCR, contracted aFRR up/down, activated aFRR up/down, activated FCR."""
    res = {k: defaultdict(float) for k in ("fcr_cap", "cap_up", "cap_down", "act_up", "act_down", "fcr_act")}
    got = defaultdict(int)
    for area in AREAS[zone]:
        w = window(first, last)
        # contracted capacity: FCR is symmetric (A03), aFRR up (A01) / down (A02)
        for proc, keys in (("A52", {"A03": "fcr_cap", "A01": "fcr_cap"}), ("A51", {"A01": "cap_up", "A02": "cap_down"})):
            xml = tb.fetch_xml(token, {"documentType": "A81", "businessType": "B95", "processType": proc,
                                       "type_MarketAgreement.Type": "A01", "controlArea_Domain": area, **w})
            for d, slots in summed(xml).items():
                if d in keys:
                    for t, v in slots.items():
                        res[keys[d]][t] += v
                    got[keys[d]] += 1
            time.sleep(0.2)
        # activated aFRR energy
        xml = tb.fetch_xml(token, {"documentType": "A83", "businessType": "A96", "controlArea_Domain": area, **w})
        for d, slots in summed(xml, keep=lambda find: find("businessType") in (None, "A96")).items():
            k = {"A01": "act_up", "A02": "act_down"}.get(d)
            if k:
                for t, v in slots.items():
                    res[k][t] += abs(v)
                got[k] += 1
        time.sleep(0.2)
        # activated FCR: most operators publish none; kept if they ever do
        xml = tb.fetch_xml(token, {"documentType": "A83", "businessType": "A95", "controlArea_Domain": area, **w})
        for d, slots in summed(xml, keep=lambda find: find("businessType") in (None, "A95")).items():
            for t, v in slots.items():
                res["fcr_act"][t] += abs(v)
            got["fcr_act"] += 1
        time.sleep(0.2)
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
            last = min(add_months(m, 1) - dt.timedelta(days=1), today)
            try:
                res, got = fetch_month(token, zone, m, last)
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
