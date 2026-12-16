"""Collect news headlines for the site's news pages.

One script, several feeds, each described by a sources file:
  scripts/news_sources.json         German BESS news      (Batteries > News)
  scripts/news_sources_oilgas.json  global upstream news  (Oil & Gas > Upstream News)
  scripts/news_sources_mining.json  global mining news    (Mining > News)
Each sources file has
  * settings  - language, keyword filters and the manual-items file (the BESS file may leave
                them out: the defaults below are the BESS ones)
  * feeds     - RSS feeds (regulators, trade press), filtered by keywords
  * entities  - companies, regulators, banks, ... each searched on Google News
  * topics    - broad Google News searches (bidding rounds, discoveries, financing, ...)
plus hand-added items in its manual file (e.g. LinkedIn posts).

Only the headline, source, date and link of each article are kept, never its text.
Items are merged into the existing file, so nothing disappears when a source is down.

Usage: python scripts/update_news.py [sources file] <path to output json>
(without a sources file it uses scripts/news_sources.json, the BESS feed)
Only the standard library is used, so the workflow needs no pip install.
"""
import email.utils
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
KEEP_DAYS = 180           # items older than this are dropped
MAX_ITEMS = 1500
GOOGLE_WINDOW = "30d"     # each Google News search looks this far back
PAUSE = 2.0               # seconds between Google requests, to stay polite (Google answers 429 if faster)
UA = "Mozilla/5.0 (compatible; commodities-news-bot/1.0; +https://tfridrich.github.io/commodities/)"

STORAGE = re.compile(
    r"batterie|speicher|\bbess\b|battery|storage|mwh\b|gwh\b", re.I)
EXCLUDE = re.compile(
    r"heimspeicher|hausspeicher|balkon|wallbox|e-auto|elektroauto|smartphone|"
    r"gasspeicher|wasserstoffspeicher|wärmespeicher|speicherfüllstand|"
    r"\bev\b|electric vehicle|home battery|residential", re.I)
GERMANY = re.compile(
    r"german|germany|deutschland|deutsch|bavaria|bayern|saxony|sachsen|brandenburg|"
    r"lower saxony|niedersachsen|schleswig|nrw|north rhine|baden|hesse|hessen|thuringia|"
    r"thüringen|mecklenburg|tennet|50hertz|amprion|transnetbw|bundesnetzagentur", re.I)
FOREIGN = re.compile(
    r"australia|australian|britain|british|\buk\b|england|scotland|ireland|texas|california|\busa?\b|"
    r"america|canada|chile|india|japan|china|chinese|philippines|liberia|macedonia|italy|italian|spain|"
    r"spanish|poland|polish|netherlands|dutch|belgium|france|french|finland|sweden|norway|romania|"
    r"bulgaria|hungary|greece|portugal|saudi|emirates|uae|south africa|new caledonia|"
    r"australien|großbritannien|grossbritannien|italien|spanien|polen|niederlande|frankreich|"
    r"schweden|finnland|rumänien|indien|cuba|kuba|mexico|mexiko|brazil|brasilien|korea|vietnam|thailand|"
    r"indonesia|malaysia|kazakhstan|kasachstan|ukraine|turkey|türkei|egypt|ägypten|morocco|israel|taiwan", re.I)
REGULATORY = re.compile(
    r"speicher|batterie|netzanschluss|baukostenzuschuss|\bbkz\b|agnes|netzentgelt|"
    r"mispel|flexib|regelenergie|regelleistung|redispatch|kapazitätsmarkt|langzeitkapazit|"
    r"überbauung|netzanschlussverfahren|reifegrad|marktintegration|bilanzkreis|"
    r"stromspeicher|energiespeicher", re.I)


def now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        dt = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def date_from_url(url):
    """BNetzA and many press pages put the date in the address (.../2026/20261001_Mispel.html)."""
    m = re.search(r"(?<!\d)(20[12]\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)", url or "")
    if m:
        return datetime(int(m[1]), int(m[2]), int(m[3]), 12, tzinfo=timezone.utc)
    m = re.search(r"/(20[012]\d)/", url or "")
    if m and int(m[1]) < now().year:
        return datetime(int(m[1]), 1, 1, tzinfo=timezone.utc)   # an older year: old enough to drop
    return None


def clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def fetch(url, tries=3, ua=None):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua or UA, "Accept": "application/rss+xml, application/xml, application/json, text/xml, */*"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if attempt + 1 == tries or e.code not in (429, 500, 502, 503):
                raise
            time.sleep(30 if e.code == 429 else 5)
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt + 1 == tries:
                raise
            time.sleep(5)


def local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_feed(data):
    """Return a list of dicts (title, url, date, source, summary) from RSS 2.0 or Atom."""
    root = ET.fromstring(data)
    out = []
    for el in root.iter():
        name = local(el.tag)
        if name not in ("item", "entry"):
            continue
        d = {"title": "", "url": "", "date": None, "source": "", "summary": ""}
        for c in el:
            n = local(c.tag)
            if n == "title":
                d["title"] = re.sub(r"^[-–\s]+", "", clean(c.text))
            elif n == "link":
                href = c.get("href")
                if href and c.get("rel", "alternate") == "alternate":
                    d["url"] = href.strip()
                elif c.text and not d["url"]:
                    d["url"] = c.text.strip()
            elif n in ("pubDate", "published", "updated", "date") and not d["date"]:
                d["date"] = parse_date(c.text)
            elif n == "source":
                d["source"] = clean(c.text)
            elif n in ("description", "summary"):
                d["summary"] = clean(c.text)[:600]
        if d["title"] and d["url"]:
            out.append(d)
    return out


def google_url(query, lang="de"):
    q = f"{query} when:{GOOGLE_WINDOW}"
    if lang == "en":
        params = {"q": q, "hl": "en-GB", "gl": "GB", "ceid": "GB:en"}
    elif lang == "en-US":
        params = {"q": q, "hl": "en-US", "gl": "US", "ceid": "US:en"}
    else:
        params = {"q": q, "hl": "de", "gl": "DE", "ceid": "DE:de"}
    return "https://news.google.com/rss/search?" + urllib.parse.urlencode(params)


STORAGE_Q = '(Batteriespeicher OR Großbatteriespeicher OR Großspeicher OR Stromspeicher OR BESS OR "battery storage")'


def norm_title(t):
    return re.sub(r"[^a-z0-9äöüß]+", " ", t.lower()).strip()


def words(t):
    return {w for w in norm_title(t).split() if len(w) > 2}


def item_id(title):
    return hashlib.sha1(norm_title(title).encode()).hexdigest()[:12]


def compile_aliases(entities):
    pats = []
    for e in entities:
        for a in e["aliases"]:
            # case-sensitive, so "RWE", "Elli" or "Flower" don't match ordinary words;
            # add spelling variants to "aliases" instead
            pats.append((re.compile(r"(?<![\w-])" + re.escape(a) + r"(?![\w-])"), e))
    return pats


def tag_entities(text, pats):
    found = []
    for p, e in pats:
        if e["name"] not in found and p.search(text):
            found.append(e["name"])
    return found


# ---------------------------------------------------------------------------
# Official sources: SEC filings, ASX announcements, Federal Register, newswires
# ---------------------------------------------------------------------------
SEC_CONTACT = os.environ.get("SEC_CONTACT", "")   # the SEC asks automated requests to name a contact
OFFICIAL_DAYS = 60                                # filings and announcements older than this are skipped
_sec_tickers = None

ITEMS_8K = {
    "1.01": "material agreement", "1.02": "agreement terminated", "1.03": "bankruptcy",
    "2.01": "acquisition or disposal completed", "2.02": "results of operations",
    "2.03": "new financing", "2.05": "restructuring costs", "2.06": "impairment",
    "3.02": "share issue", "5.01": "change of control", "5.02": "management change",
    "7.01": "investor disclosure", "8.01": "other events"}
FORMS = {"10-K": "annual report", "10-Q": "quarterly report", "20-F": "annual report",
         "40-F": "annual report", "S-4": "merger registration", "SC TO-T": "tender offer"}
NOISE_6K = re.compile(r"^(form )?6-?k|own shares|voting rights|pdmr|director|block listing|holding\(s\) in company|"
                      r"transaction in|report of foreign|exhibit|cover|press release$|^$", re.I)
NOISE_ASX = re.compile(r"buy-?back|director'?s'? interest|application for quotation|unquoted securities|substantial holder|"
                       r"appendix \d|cleansing|proposed issue|issue of securities|quotation of securities|notification of|"
                       r"change of address|company secretary|trading halt|reinstatement|constitution|proxy|"
                       r"notice of (annual )?general meeting|letter to shareholders|investor presentation$", re.I)


def sec_cik(ticker):
    global _sec_tickers
    if _sec_tickers is None:
        data = json.loads(fetch("https://www.sec.gov/files/company_tickers.json",
                                ua=f"commodities-news-bot {SEC_CONTACT}"))
        _sec_tickers = {v["ticker"].upper(): int(v["cik_str"]) for v in data.values()}
    cik = _sec_tickers.get(ticker.upper())
    if cik is None:
        raise ValueError(f"ticker {ticker} not found at the SEC")
    return cik


def sec_items(entity):
    """Recent material SEC filings of one company, as headline items."""
    if not SEC_CONTACT:
        raise RuntimeError("SEC_CONTACT is not set in the workflow")
    cik = sec_cik(entity["sec"])
    d = json.loads(fetch(f"https://data.sec.gov/submissions/CIK{cik:010d}.json",
                         ua=f"commodities-news-bot {SEC_CONTACT}"))
    rec = d["filings"]["recent"]
    since = now() - timedelta(days=OFFICIAL_DAYS)
    out = []
    for i, form in enumerate(rec["form"]):
        date = parse_date(rec["acceptanceDateTime"][i]) or parse_date(rec["filingDate"][i] + "T12:00:00Z")
        if date < since:
            break
        desc = (rec.get("primaryDocDescription") or [""] * len(rec["form"]))[i] or ""
        if form == "8-K":
            items = [x.strip() for x in (rec.get("items") or [""] * len(rec["form"]))[i].split(",") if x.strip()]
            what = [ITEMS_8K[x] for x in items if x in ITEMS_8K]
            if not what:
                continue
            text = ", ".join(dict.fromkeys(what))
        elif form in FORMS:
            text = FORMS[form]
        elif form == "6-K":
            if NOISE_6K.search(desc.strip()) or len(desc.strip()) < 8:
                continue
            text = desc.strip()
        else:
            continue
        acc = rec["accessionNumber"][i]
        doc = rec["primaryDocument"][i]
        url = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc}"
        out.append({"title": f'{entity["name"]} {form}: {text[:1].upper() + text[1:]}', "url": url,
                    "date": date, "source": "SEC filing", "summary": ""})
    return out


def asx_items(entity):
    """Recent ASX announcements of one company (routine notices left out)."""
    code = entity["asx"].upper()
    d = json.loads(fetch(f"https://asx.api.markitdigital.com/asx-research/1.0/companies/{code.lower()}/announcements"))
    since = now() - timedelta(days=OFFICIAL_DAYS)
    out = []
    for a in (d.get("data") or {}).get("items", []):
        head = clean(a.get("headline", ""))
        date = parse_date(a.get("date"))
        if not head or not date or date < since or NOISE_ASX.search(head):
            continue
        sens = " (price sensitive)" if a.get("isPriceSensitive") else ""
        named = any(head.lower().startswith(x.lower()) for x in [entity["name"]] + entity.get("aliases", []))
        out.append({"title": head if named else f"{entity['name']}: {head}", "url": f"https://www.asx.com.au/markets/trade-our-cash-market/announcements.{code.lower()}",
                    "date": date, "source": f"ASX announcement{sens}", "summary": ""})
    return out


def fedreg_items(src):
    """US Federal Register documents (notices, rules) of given agencies."""
    q = [("order", "newest"), ("per_page", "40")]
    for a in src["agencies"]:
        q.append(("conditions[agencies][]", a))
    if src.get("term"):
        q.append(("conditions[term]", src["term"]))
    d = json.loads(fetch("https://www.federalregister.gov/api/v1/documents.json?" + urllib.parse.urlencode(q)))
    since = now() - timedelta(days=OFFICIAL_DAYS)
    out = []
    for r in d.get("results", []):
        date = parse_date((r.get("publication_date") or "") + "T12:00:00Z")
        if not date or date < since or not r.get("title"):
            continue
        out.append({"title": clean(r["title"]), "url": r.get("html_url", ""), "date": date,
                    "source": f'Federal Register ({src["name"]})', "summary": clean(r.get("abstract") or "")})
    return out


def main(out_path, cfg_path=os.path.join(HERE, "news_sources.json")):
    cfg = json.load(open(cfg_path, encoding="utf-8"))
    entities, topics, feeds = cfg["entities"], cfg["topics"], cfg["feeds"]
    st = cfg.get("settings", {})
    rx = lambda key, default: re.compile(st[key], re.I) if st.get(key) else default
    relevant = rx("relevance", STORAGE)              # a headline must match this where a source asks
    exclude = rx("exclude", EXCLUDE)                 # headlines matching this are always dropped
    regulatory = rx("regulatory", REGULATORY)        # for regulator feeds
    if "country" in st:                              # null: global feed, no country filter
        home = re.compile(st["country"], re.I) if st["country"] else None
        abroad = re.compile(st["foreign"], re.I) if st.get("foreign") else None
    else:
        home, abroad = GERMANY, FOREIGN
    lang = st.get("lang", "de")
    entity_q = st.get("entity_query", STORAGE_Q)
    pause = st.get("pause", PAUSE)
    foreign = lambda t: bool(abroad and abroad.search(t) and not (home and home.search(t)))
    ent_by_name = {e["name"]: e for e in entities}
    pats = compile_aliases(entities)

    try:
        store = json.load(open(out_path, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        store = {"items": []}
    items = {it["id"]: it for it in store.get("items", [])}
    first_run = not items
    cutoff = now() - timedelta(days=KEEP_DAYS)
    for it in items.values():                      # repair items from older versions of this script
        if "ttags" not in it:
            it["ttags"] = tag_entities(it["title"], pats)
            it["qtags"] = [t for t in it.get("tags", []) if t not in it["ttags"]]
            it["cats0"] = [c for c in it.get("categories", []) if c in ("Regulator", "Trade press", "Market", "Stadtwerke", "Manual")] or it.get("categories", [])[:1]
        ud = date_from_url(it["url"])
        if ud and abs((ud - parse_date(it["date"])).days) > 2:
            it["date"] = iso(ud)
        it["title"] = re.sub(r"^[-–\s]+", "", it["title"])
    status = []
    added = 0

    def add(raw, category, via, entity=None):
        nonlocal added
        title, source = raw["title"], raw["source"]
        # Google News titles end in " - Publisher"
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].strip()
        if not title:
            return None
        date = raw["date"] or date_from_url(raw["url"])
        if date is None:
            if first_run:          # undated items on the first run may be years old: skip them
                return None
            date = now()
        if date < cutoff:
            return None
        iid = item_id(title)
        if iid in items:
            it = items[iid]
            if entity and entity not in it["qtags"]:
                it["qtags"].append(entity)
            if category not in it["cats0"]:
                it["cats0"].append(category)
            it["via"] = list(dict.fromkeys(it["via"] + [via]))
            return iid
        items[iid] = {"id": iid, "title": title, "url": raw["url"], "source": source,
                      "date": iso(date), "first_seen": iso(now()), "ttags": tag_entities(title, pats),
                      "qtags": [entity] if entity else [], "cats0": [category], "via": [via]}
        added += 1
        return iid

    jobs = []
    for f in feeds:
        jobs.append(("feed", f))
    for e in entities:
        jobs.append(("entity", e))
    for t in topics:
        jobs.append(("topic", t))
    for e in entities:                      # official sources of the same companies
        if e.get("sec"):
            jobs.append(("sec", e))
        if e.get("asx"):
            jobs.append(("asx", e))
    for f in cfg.get("fedreg", []):
        jobs.append(("fedreg", f))
    official_rx = re.compile(st["official_noise"], re.I) if st.get("official_noise") else None
    t0 = time.time()
    total = len(jobs)

    for n, (kind, src) in enumerate(jobs, 1):
        label = src.get("name", "")
        if kind in ("sec", "asx", "fedreg"):
            kept = 0
            try:
                raw_items = {"sec": sec_items, "asx": asx_items, "fedreg": fedreg_items}[kind](src)
                for r in raw_items:
                    if official_rx and official_rx.search(r["title"]):
                        continue
                    if kind == "fedreg":
                        if src.get("filter") == "relevance" and not relevant.search(r["title"]):
                            continue
                        iid = add(r, "Regulator", "fedreg")
                        if iid and "Official" not in items[iid]["cats0"]:
                            items[iid]["cats0"].append("Official")
                    else:
                        add(r, "Official", kind, entity=src["name"])
                    kept += 1
                status.append({"source": f"{label} ({kind})", "kind": kind, "ok": True, "found": len(raw_items), "kept": kept})
            except Exception as e:
                status.append({"source": f"{label} ({kind})", "kind": kind, "ok": False, "error": str(e)[:200]})
                kept = f"FAILED ({str(e)[:80]})"
            el = time.time() - t0
            eta = el / n * (total - n)
            print(f"[{n:>3}/{total}] {el:5.0f}s, ~{eta:4.0f}s left  {kind:<6} {label[:40]:<40} kept {kept}", flush=True)
            time.sleep(0.3 if kind == "sec" else 0.6)
            continue
        if kind == "feed":
            url = src["url"]
        elif kind == "entity":
            url = google_url(f'{src["query"]} {entity_q}', src.get("lang", lang))
        else:
            url = google_url(src["query"], src.get("lang", lang))
        kept = 0
        try:
            raw_items = parse_feed(fetch(url))
            for r in raw_items:
                text = f'{r["title"]} {r["summary"]}'
                head = r["title"]
                if exclude.search(head) or foreign(head):
                    continue
                if kind == "feed":
                    flt = src.get("filter", "storage")
                    if flt == "regulatory" and not regulatory.search(text):
                        continue
                    if flt.startswith(("storage", "relevance")) and not relevant.search(head):
                        continue
                    if flt.endswith("+germany") and home and not home.search(text):
                        continue
                    if flt == "entities" and not tag_entities(head, pats):
                        continue
                    if src.get("official") and official_rx and official_rx.search(head):
                        continue
                    r["source"] = r["source"] or src["name"]
                    co = src.get("company") if src.get("company") in ent_by_name else None
                    iid = add(r, src["category"], src["id"], entity=co)   # a company's own feed is tagged with it
                    if src.get("official") and iid and "Official" not in items[iid]["cats0"]:
                        items[iid]["cats0"].append("Official")
                else:
                    if src.get("strict") and not relevant.search(head):
                        continue
                    if home and src.get("lang") == "en" and not home.search(head):
                        continue
                    if kind == "entity":
                        add(r, src["category"], "google", entity=src["name"])
                    else:
                        add(r, src["category"], "google")
                kept += 1
            status.append({"source": label, "kind": kind, "ok": True, "found": len(raw_items), "kept": kept})
        except Exception as e:  # one broken source must not stop the run
            status.append({"source": label, "kind": kind, "ok": False, "error": str(e)[:200]})
            kept = f"FAILED ({str(e)[:80]})"
        el = time.time() - t0
        eta = el / n * (total - n)
        print(f"[{n:>3}/{total}] {el:5.0f}s, ~{eta:4.0f}s left  {kind:<6} {label[:40]:<40} kept {kept}", flush=True)
        if kind != "feed":
            time.sleep(pause)

    # hand-added items (LinkedIn posts etc.)
    manual_path = os.path.join(HERE, st.get("manual", "news_manual.json"))
    try:
        manual = json.load(open(manual_path, encoding="utf-8")).get("items", [])
    except (FileNotFoundError, json.JSONDecodeError):
        manual = []
    for m in manual:
        if not (m.get("title") and m.get("url")):
            continue
        r = {"title": m["title"], "url": m["url"], "source": m.get("source", "LinkedIn"),
             "date": parse_date(m.get("date")) or now(), "summary": ""}
        add(r, m.get("category", "Manual"), "manual", entity=m.get("company") if m.get("company") in ent_by_name else None)

    # drop old items, group near-duplicate headlines (same story from several outlets)
    for it in items.values():
        # a company found only by its search (not named in the headline) is tagged, unless the
        # same article turned up in 3+ company searches: then it's a general article
        q = [t for t in it["qtags"] if t not in it["ttags"]]
        it["tags"] = it["ttags"] + (q if len(q) <= 2 else [])
        cats = list(it["cats0"])
        for t in it["tags"]:
            c = ent_by_name[t]["category"] if t in ent_by_name else None
            if c and c not in cats:
                cats.append(c)
        it["categories"] = cats
    keep = [it for it in items.values() if parse_date(it["date"]) >= cutoff
            and not foreign(it["title"])]
    keep.sort(key=lambda it: it["date"], reverse=True)
    for it in keep:
        it.pop("dupe_of", None)
    for i, a in enumerate(keep):
        if a.get("dupe_of"):
            continue
        wa, da = words(a["title"]), parse_date(a["date"])
        for b in keep[i + 1:]:
            if b.get("dupe_of") or abs((parse_date(b["date"]) - da).days) > 4:
                continue
            wb = words(b["title"])
            if wa and wb and len(wa & wb) / len(wa | wb) >= 0.6:
                b["dupe_of"] = a["id"]
    keep = keep[:MAX_ITEMS]

    ok = sum(1 for s in status if s["ok"])
    out = {"updated": iso(now()), "sources_ok": ok, "sources_total": len(status),
           "status": status, "items": keep}
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=0, separators=(",", ":"))
    os.replace(tmp, out_path)
    print(f"Done in {time.time() - t0:.0f}s: {added} new items, {len(keep)} kept, {ok}/{len(status)} sources answered.")
    if ok == 0:
        print("::warning::No news source answered.")
    elif ok < len(status):
        bad = ", ".join(s["source"] for s in status if not s["ok"])
        print(f"::notice::Sources that failed this run: {bad}")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        main(sys.argv[2], os.path.join(HERE, os.path.basename(sys.argv[1])) if not os.path.exists(sys.argv[1]) else sys.argv[1])
        sys.exit(0)
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/update_news.py <path to news.json>")
    main(sys.argv[1])
