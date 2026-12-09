"""Collect German BESS news for the Batteries > News tab.

Reads the sources in scripts/news_sources.json:
  * feeds     - RSS feeds (BNetzA, pv magazine, Energy-Storage.news, ...), filtered for storage news
  * entities  - developers, utilities, optimisers and banks, each searched on Google News
  * topics    - broad Google News searches (Stadtwerke, Großbatteriespeicher, financing)
plus hand-added items in scripts/news_manual.json (e.g. LinkedIn posts).

Only the headline, source, date and link of each article are kept, never its text.
Items are merged into the existing file, so nothing disappears when a source is down.

Usage: python scripts/update_news.py <path to news.json>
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
PAUSE = 1.2               # seconds between Google requests, to stay polite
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


def clean(text):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    return re.sub(r"\s+", " ", text).strip()


def fetch(url, tries=2):
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt + 1 == tries:
                raise
            time.sleep(4)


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
                d["title"] = clean(c.text)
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


def main(out_path):
    cfg = json.load(open(os.path.join(HERE, "news_sources.json"), encoding="utf-8"))
    entities, topics, feeds = cfg["entities"], cfg["topics"], cfg["feeds"]
    ent_by_name = {e["name"]: e for e in entities}
    pats = compile_aliases(entities)

    try:
        store = json.load(open(out_path, encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        store = {"items": []}
    items = {it["id"]: it for it in store.get("items", [])}
    cutoff = now() - timedelta(days=KEEP_DAYS)
    status = []
    added = 0

    def add(raw, category, via, entity=None):
        nonlocal added
        title, source = raw["title"], raw["source"]
        # Google News titles end in " - Publisher"
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].strip()
        if not title:
            return
        date = raw["date"] or now()
        if date < cutoff:
            return
        tags = tag_entities(title, pats)
        if entity and entity not in tags:
            tags.insert(0, entity)
        cats = []
        for t in tags:
            c = ent_by_name[t]["category"]
            if c not in cats:
                cats.append(c)
        if category not in cats:
            cats.insert(0, category)
        iid = item_id(title)
        if iid in items:
            it = items[iid]
            it["tags"] = list(dict.fromkeys(it["tags"] + tags))
            it["categories"] = list(dict.fromkeys(it["categories"] + cats))
            it["via"] = list(dict.fromkeys(it["via"] + [via]))
            return
        items[iid] = {"id": iid, "title": title, "url": raw["url"], "source": source,
                      "date": iso(date), "first_seen": iso(now()), "categories": cats,
                      "tags": tags, "via": [via]}
        added += 1

    jobs = []
    for f in feeds:
        jobs.append(("feed", f))
    for e in entities:
        jobs.append(("entity", e))
    for t in topics:
        jobs.append(("topic", t))
    t0 = time.time()
    total = len(jobs)

    for n, (kind, src) in enumerate(jobs, 1):
        label = src.get("name", "")
        if kind == "feed":
            url = src["url"]
        elif kind == "entity":
            url = google_url(f'{src["query"]} {STORAGE_Q}')
        else:
            url = google_url(src["query"], src.get("lang", "de"))
        kept = 0
        try:
            raw_items = parse_feed(fetch(url))
            for r in raw_items:
                text = f'{r["title"]} {r["summary"]}'
                head = r["title"]
                if EXCLUDE.search(head):
                    continue
                if kind == "feed":
                    flt = src.get("filter", "storage")
                    if flt == "regulatory" and not REGULATORY.search(text):
                        continue
                    if flt.startswith("storage") and not STORAGE.search(head):
                        continue
                    if flt == "storage+germany" and not GERMANY.search(text):
                        continue
                    r["source"] = r["source"] or src["name"]
                    add(r, src["category"], src["id"])
                else:
                    if src.get("strict") and not STORAGE.search(head):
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
            time.sleep(PAUSE)

    # hand-added items (LinkedIn posts etc.)
    manual_path = os.path.join(HERE, "news_manual.json")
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
    keep = [it for it in items.values() if parse_date(it["date"]) >= cutoff]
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
    if len(sys.argv) != 2:
        sys.exit("Usage: python scripts/update_news.py <path to news.json>")
    main(sys.argv[1])
