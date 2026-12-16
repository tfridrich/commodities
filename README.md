# Day-ahead TB spreads – Austria and Germany-Luxembourg

A free, self-updating website showing daily, weekly, monthly and yearly TB1, TB2 and TB4
day-ahead price spreads for the AT and DE-LU bidding zones.

**How it works:** every day GitHub runs `scripts/update_tb.py`. The script fetches the
latest day-ahead prices from the ENTSO-E Transparency Platform, calculates the spreads and
saves them in `docs/data/tb_daily.json`. GitHub Pages then publishes `docs/index.html`,
which reads that file. You don't need a server, and it costs nothing.

The data is already filled in from 1 Jan 2019 to 12 Nov 2026, so the site works as soon as it's published. The API key only lets it add new days.

---

## 1. Request an ENTSO-E API key (free, takes a few days)

1. Register at <https://transparency.entsoe.eu/> (top right: *Login* → *Register*).
2. Send an email to **transparency@entsoe.eu** with the subject **"Restful API access"**
   and the email address of your new account in the body.
3. Once they confirm, log in and go to *My Account Settings* → *Web API Security Token*
   → *Generate a new token*. Copy the token.

## 2. Put the files on GitHub

1. On GitHub: **New repository** → name it e.g. `tb-spreads` → **Public**
   (GitHub Pages is free for public repositories) → *Create repository*.
2. On the empty repository page click **uploading an existing file** and drag in the
   contents of this folder (`docs`, `scripts`, `README.md`) → *Commit changes*.
3. The `.github` folder is hidden on most computers, so add the workflow by hand:
   *Add file* → *Create new file* → type the name `.github/workflows/update.yml` → paste
   the contents of that file from this folder → *Commit changes*.

## 3. Switch on the website

1. Repository **Settings** → **Pages** → under *Build and deployment*, set **Source** to
   **GitHub Actions**.
2. Go to the **Actions** tab (click *I understand… enable them* if asked) → choose
   **Update TB spreads and publish site** → **Run workflow**.
3. After about a minute your site is live at
   `https://<your-github-username>.github.io/commodities/`
   (the address is also shown in *Settings* → *Pages*).

Until you add the key (step 4), the site shows the stored data up to 12 Nov 2026. The workflow shows a yellow warning about the missing key, which is expected.

## 4. Add the API key so it updates itself

1. Repository **Settings** → **Secrets and variables** → **Actions** →
   **New repository secret**.
2. Name: `ENTSOE_API_KEY` · Secret: the token from step 1 → *Add secret*.
3. Run the workflow once by hand (as in 3.2) to fill the gap since 12 Nov 2026.

From then on it runs by itself twice a day, at 12:17 and 15:47 UTC, shortly after
ENTSO-E publishes the next day's prices. Each run that finds new prices commits the
updated data file and republishes the site.

To rebuild everything from scratch, run the workflow by hand and enter a start date such
as `2019-01-01` in the *since* field.

## 5. Show it on your Odoo website

In Odoo go to **Website** → **Edit**, drag an **Embed Code** block (in the *Content* or *Dynamic Content* group, depending on your Odoo version) onto the page, and
paste one of these (replace the address with yours):

Full page (chart, latest day, all tables):

```html
<iframe src="https://<your-github-username>.github.io/commodities/"
        title="Day-ahead TB spreads, Austria and Germany"
        style="width:100%; height:2400px; border:0;" loading="lazy"></iframe>
```

Compact version (headline, chart and latest day only):

```html
<iframe src="https://<your-github-username>.github.io/commodities/?view=compact&theme=light"
        title="Day-ahead TB spreads, Austria and Germany"
        style="width:100%; height:1000px; border:0;" loading="lazy"></iframe>
```

`theme=light` or `theme=dark` fixes the colour scheme; without it the page follows the
visitor's system setting. Adjust `height` so nothing is cut off on your page layout.

## 6. Oil & gas prices: GitHub plus your PC

Yahoo Finance refuses most requests from GitHub's servers, so the oil & gas data is updated from
three places, and whichever gets through first fills the gaps:

- **GitHub, automatically:** exchange rates from the ECB, and (with a free EIA key) WTI and Henry Hub
  front-month prices and the EIA spot prices. It still tries Yahoo, but only for missing days.
- **Your PC, whenever it is on:** the `local_runner` folder. A scheduled task tries Yahoo from your
  connection at 07:15, 19:15 and after you log on (and catches up if the PC was off), then uploads
  the new data to GitHub. Brent, TTF, NBP and the forward curves mainly come from here.

**EIA key (free):** register at <https://www.eia.gov/opendata/register.php>, then in the repository
*Settings* → *Secrets and variables* → *Actions* → *New repository secret*, name `EIA_API_KEY`.

**GitHub token for the PC:** <https://github.com/settings/personal-access-tokens/new> →
name it e.g. `commodities PC`, expiration up to 1 year, *Repository access* → *Only select
repositories* → `commodities`, *Permissions* → *Repository permissions* → *Contents* →
**Read and write** → *Generate token*, and copy it.

**Set up the PC:** copy the `local_runner` folder anywhere on your PC (e.g. *Documents*),
double-click `setup.bat`, paste the token (and the EIA key if you have one). It runs once to test
and creates the scheduled task. `run_now.bat` runs it on demand, `update_log.txt` shows what happened,
`uninstall.bat` removes the task. When the token expires, run `setup.bat` again with a new one.

## 7. News feeds (Batteries > News, Oil & Gas > Upstream News, Mining > News)

Three news pages share one script, `scripts/update_news.py`, each with its own sources file,
manual file and workflow:

| Page | Sources | Hand-added items | Workflow | Output on `news-data` |
| --- | --- | --- | --- | --- |
| Batteries > News (German BESS) | `scripts/news_sources.json` | `scripts/news_manual.json` | *Collect BESS news* | `news.json` |
| Oil & Gas > Upstream News (global) | `scripts/news_sources_oilgas.json` | `scripts/news_manual_oilgas.json` | *Collect upstream oil & gas news* | `news-oilgas.json` |
| Mining > News (global) | `scripts/news_sources_mining.json` | `scripts/news_manual_mining.json` | *Collect mining news* | `news-mining.json` |

Each workflow runs every 3 hours, at different times so Google News isn't asked everything at
once. It reads the trade-press and regulator RSS feeds and searches Google News for each
company and topic in its sources file. Only the headline, source, date and link are kept. The
files live on the `news-data` branch (like the podcasts log), so the runs never trigger a site
rebuild; no secrets are needed.

- **Add or remove a company:** edit the sources file on GitHub. Each company has `aliases`
  (names looked for in headlines) and `strict` (`true` keeps only headlines that also match the
  feed's keyword filter: use it for big companies whose news is mostly about other things).
  `settings` in the oil & gas and mining files holds the language and the keyword filters.
  Saving the file starts a run.
- **Company releases and filings** come straight from the source and show under the
  *Company releases & filings* filter: SEC filings (for companies with a `"sec"` ticker in the
  sources file), ASX announcements (`"asx"` code), US Federal Register notices (`"fedreg"` list)
  and the newswire feeds marked `"official": true`. Routine notices (dividends, buy-backs, share
  dealings, conference calls) are dropped by `settings.official_noise`.
- **SEC contact (once):** the SEC asks automated requests to name a contact email. Add it under
  *Settings → Secrets and variables → Actions → Variables → New repository variable*, name
  `SEC_CONTACT`, value: your email. Without it the SEC filings are skipped (the run log says so).
- **Add a LinkedIn post by hand:** add a block to `items` in the manual file (each file shows an
  example). Saving the file starts a run.
- **Check what happened:** Actions tab → the workflow → latest run lists every source with how
  many headlines it kept, and which ones failed.
- **Test on your PC:** `python scripts/update_news.py scripts/news_sources_oilgas.json news-oilgas.json`
  (or the BESS or mining file) shows the progress per source and writes the file locally.

## 8. Germany energy balance (gas daily, oil and coal monthly)

The page `docs/balance/` ("Energy balance DE" in the top menu) shows Germany's daily natural
gas balance: pipeline imports by border country, LNG, German production, storage withdrawal
and injection, exports and consumption (households and small business vs. industry and power).

* **Script:** `scripts/update_gas_balance.py` writes `docs/data/gas_balance.json`.
* **Workflow:** `.github/workflows/update-gas-balance.yml` runs twice a day (13:41 and 05:41
  UTC). **No API key is needed**: both sources are free and open.
  * ENTSOG Transparency Platform: daily physical flows at every German entry/exit point.
  * Trading Hub Europe: daily aggregated consumption (SLP and RLM), from 1 Oct 2021.
* **Oil tab:** `scripts/update_oil_balance.py` writes `docs/data/oil_balance.json` from
  Eurostat's monthly oil statistics (open API, no key; for Germany these are BAFA's official
  figures). It runs in the same workflow; Eurostat adds a month about 2-3 months after it
  ends, and the script takes a few seconds, so checking daily costs nothing.
* **Coal tab:** `scripts/update_coal_balance.py` writes `docs/data/coal_balance.json` from
  Eurostat (open API, no key): the monthly coal balance (hard coal, lignite, coke), monthly
  hard coal imports by country of dispatch (Comext, code 2701) and annual imports by true
  country of origin. The daily "coal burned in power plants" estimate is calculated in the
  page from `generation.json` (Power workflow), calibrated on the last 12 official months.
* **First run:** *Actions* -> **Update Germany energy balance and publish site** -> *Run
  workflow*. With no data file yet it builds the full history from Oct 2021 by itself
  (10-20 minutes; the log shows elapsed seconds for every request). Afterwards each run only
  refreshes the last 45 days (ENTSOG corrections) and the last 100 days of consumption
  (THE replaces preliminary values with final ones). To rebuild everything, type `yes` in
  the *full* field.
* **Check:** the script prints supply, demand and the statistical difference for the latest
  day. From 2023 on the difference is mostly within ±3%; the page shows it as its own chart.
  The gas-storage level on the same page comes from the existing AGSI+ data
  (`gas_storage.json`, oil & gas workflow).

## Notes

- **TBx** = average of the x most expensive hourly prices minus the average of the x cheapest,
  in €/MWh. Multiply by x for €/MW per day (one full cycle of an x-hour battery).
- Since 1 Oct 2025 the day-ahead auction trades 15-minute products. Quarter-hours are
  averaged to hourly prices first, so the series stays comparable with earlier years.
- Delivery days follow Central European time (23 and 25-hour days at the clock changes).
- Prices are the SDAC auction (ENTSO-E classification sequence 1). The separate EXAA
  auction that ENTSO-E also publishes for AT and DE-LU is ignored.
- GitHub may pause scheduled runs after 60 days without repository activity. The daily
  data commits normally prevent that. If it ever happens, re-enable the workflow in the
  **Actions** tab.
- To run it on your own computer: `ENTSOE_API_KEY=... python scripts/update_tb.py`
  (Python 3.9+, no extra packages needed).
