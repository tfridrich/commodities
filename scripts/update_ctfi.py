"""
China Import Crude Oil Tanker Freight Index (CTFI) of the Shanghai Shipping Exchange.

The CTFI covers VLCC crude oil voyages to China: CT1 Ras Tanura (Middle East Gulf) - Ningbo,
CT2 West Africa (Malongo/Djeno) - Ningbo, and CT4 US Gulf (STS) - Ningbo, each as index points,
Worldscale, US$ per tonne and time-charter equivalent earnings (US$ per day), plus the composite
index (base 28 Nov 2012 = 1000). It is published every working day on the website of the Shanghai
Shipping Exchange's information service (www.sse.net.cn, "provided with the authorisation of the
Shanghai Shipping Exchange").

The page shows only the latest day, so this script adds each new day to docs/data/ctfi.json; the
history grows from the first run on. Runs in .github/workflows/update-metals.yml (economics part).
"""
import datetime as dt
import html
import json
import re
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "data" / "ctfi.json"
URL = "https://www.sse.net.cn/index/singleIndex?indexType=ctfi"
UA = "commodities-site/1.0 (+https://tfridrich.github.io/commodities/; daily update via GitHub Actions)"

ROUTES = {
    "CT1": ("Middle East Gulf - China", "Ras Tanura to Ningbo, VLCC 270,000 t"),
    "CT2": ("West Africa - China", "Malongo/Djeno to Ningbo, VLCC 260,000 t"),
    "CT4": ("US Gulf - China", "US Gulf (STS) to Ningbo, VLCC 270,000 t"),
}
UNITS = {"点": "pts", "WS": "ws", "美元/吨": "usd_t", "美元/天(标准航速)": "tce", "美元/天(经济航速)": "tce_eco",
         "万美元": "lump_10k_usd"}


class Table(HTMLParser):
    """Rows of the first table with class lb1, as lists of cell texts."""

    def __init__(self):
        super().__init__()
        self.rows, self.in_table, self.cell, self.row = [], 0, None, None
        self.title = ""
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "table" and "lb1" in (a.get("class") or "") and not self.rows:
            self.in_table = 1
        elif tag == "div" and "title2" in (a.get("class") or ""):
            self.in_title = True
        elif self.in_table and tag == "tr":
            self.row = []
        elif self.in_table and tag == "td":
            self.cell = ""
        elif tag == "br" and self.cell is not None:
            self.cell += " "

    def handle_endtag(self, tag):
        if tag == "table" and self.in_table:
            self.in_table = 0
        elif tag == "div" and self.in_title:
            self.in_title = False
        elif self.in_table and tag == "td" and self.cell is not None:
            self.row.append(re.sub(r"\s+", " ", self.cell).strip())
            self.cell = None
        elif self.in_table and tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data
        if self.in_title:
            self.title += data


def num(s):
    try:
        return float(s.replace(",", ""))
    except (ValueError, AttributeError):
        return None


def fetch():
    req = urllib.request.Request(URL, headers={"User-Agent": UA, "Accept-Language": "en,zh;q=0.8"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # noqa: BLE001
            print(f"  attempt {attempt + 1}: {e}")
            time.sleep(5 * (attempt + 1))
    raise SystemExit("The CTFI page could not be loaded.")


def parse(page):
    t = Table()
    t.feed(page)
    m = re.search(r"(\d{4}-\d{2}-\d{2})", t.title)
    if not m:
        raise SystemExit(f"No date on the CTFI page (title: {t.title.strip()[:120]!r})")
    day = m.group(1)
    values, route = {}, None
    for row in t.rows[1:]:
        if len(row) >= 7:                           # first row of a route (or the composite)
            name = html.unescape(row[0])
            code = re.search(r"\((CT\d)\)", name)
            route = code.group(1) if code else ("ctfi" if "综合" in name else None)
            unit, value = row[3], row[5]
        elif len(row) >= 3:                         # further units of the same route
            unit, value = row[0], row[1]
        else:
            continue
        key = UNITS.get(unit.strip())
        v = num(value)
        if route and key and v is not None:
            values["ctfi" if route == "ctfi" else f"{route.lower()}_{key}"] = v
    if "ctfi" not in values:
        raise SystemExit(f"No composite index found on the CTFI page ({len(t.rows)} table rows)")
    return day, values


def main():
    day, values = parse(fetch())
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    series = old.get("series") or {}
    meta = {"ctfi": ("CTFI composite", "Composite index of the three routes, 28 Nov 2012 = 1000", "pts")}
    for code, (label, desc) in ROUTES.items():
        c = code.lower()
        meta.update({f"{c}_pts": (f"{code} {label}", desc, "pts"), f"{c}_ws": (f"{code} {label}", desc, "WS"),
                     f"{c}_usd_t": (f"{code} {label}", desc, "USD/t"),
                     f"{c}_tce": (f"{code} {label}", desc + ", time-charter equivalent at standard speed", "USD/day"),
                     f"{c}_tce_eco": (f"{code} {label}", desc + ", time-charter equivalent at economic speed", "USD/day"),
                     f"{c}_lump_10k_usd": (f"{code} {label}", desc + ", lump sum per voyage", "10k USD")})
    new = 0
    for key, v in values.items():
        label, desc, unit = meta.get(key, (key, "", ""))
        s = series.setdefault(key, {"label": label, "desc": desc, "unit": unit, "data": {}})
        if s["data"].get(day) != v:
            new += 1
        s["data"][day] = v
        s["data"] = dict(sorted(s["data"].items()))
    out = {"updated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "latest": day,
           "source": "Shanghai Shipping Exchange, China Import Crude Oil Tanker Freight Index (CTFI)",
           "source_url": URL, "series": series}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    print(f"CTFI {day}: composite {values['ctfi']:,.2f}; {len(values)} values, {new} new or changed; "
          f"{len(series['ctfi']['data'])} days in the file")


if __name__ == "__main__":
    sys.exit(main())
