/* News pages: Batteries > News (German BESS), Oil & Gas > Upstream News and Mining > News.
   Each page's #panel-news says which file to load (data-feed: news, news-oilgas, news-mining)
   and how to introduce it (data-lede). The files are written by the update-news*.yml workflows.
   The file lives on the news-data branch and is read straight from GitHub, so new items
   show up without rebuilding the site. Uses the page's CSS variables. */
(function () {
  const params = new URLSearchParams(location.search);
  const sourceFor = (feed) => {
    const local = params.get('newsSrc');                 // for testing: a relative path only
    if (local && /^[\w./-]+$/.test(local) && !local.includes('//')) return local;
    const gh = location.hostname.endsWith('.github.io');
    const owner = gh ? location.hostname.split('.')[0] : 'tfridrich';
    const repo = gh ? (location.pathname.split('/')[1] || 'commodities') : 'commodities';
    return `https://raw.githubusercontent.com/${owner}/${repo}/news-data/${feed}.json`;
  };
  const PAGE = 60;
  const CATS = { Utility: ['Utility', 'Stadtwerke'], Bank: ['Bank'] };

  const css = `
  .news-controls { display: flex; flex-wrap: wrap; gap: 10px 18px; align-items: center; margin: 18px 0 6px; }
  .news-controls .seg { max-width: 100%; overflow-x: auto; scrollbar-width: none; }
  @media (min-width: 700px) { .news-controls .seg { flex-wrap: wrap; overflow: visible; } }
  .news-controls .seg button { white-space: nowrap; flex: 0 0 auto; }
  .news-find { display: flex; gap: 8px; flex-wrap: wrap; }
  .news-find select, .news-find input { font: inherit; font-size: 14px; color: var(--ink); background: var(--surface); border: 1px solid var(--rule); border-radius: 4px; padding: 6px 8px; }
  .news-find input { width: 220px; max-width: 100%; }
  .news-list { margin-top: 10px; }
  .news-day { font-size: 13px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--ink-2); margin: 22px 0 0; padding-bottom: 6px; border-bottom: 2px solid var(--ink); }
  .news-item { padding: 11px 0; border-bottom: 1px solid var(--rule); }
  .news-item a.news-t { font-size: 16px; font-weight: 560; color: var(--ink); text-decoration: none; line-height: 1.35; }
  .news-item a.news-t:hover { text-decoration: underline; }
  .news-meta { font-size: 13px; color: var(--ink-2); margin-top: 4px; display: flex; flex-wrap: wrap; gap: 4px 10px; align-items: center; }
  .news-chip { font: inherit; font-size: 12px; color: var(--ink); background: var(--surface); border: 1px solid var(--rule); border-radius: 999px; padding: 0 8px; cursor: pointer; line-height: 20px; }
  .news-chip:hover { border-color: var(--ink-2); }
  .news-cat { font-size: 11px; font-weight: 600; letter-spacing: .04em; text-transform: uppercase; color: var(--ink-2); }
  .news-also { font-size: 13px; color: var(--ink-2); margin-top: 4px; }
  .news-also a { color: inherit; }
  .news-empty { color: var(--ink-2); padding: 14px 0; }
  .news-more { font: inherit; font-size: 14px; margin-top: 14px; color: var(--ink); background: var(--surface); border: 1px solid var(--rule); border-radius: 4px; padding: 7px 14px; cursor: pointer; }`;

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const safeUrl = (u) => (/^https?:\/\//.test(u || '') ? u : '#');
  const dayKey = (iso) => new Date(iso).toLocaleDateString('en-CA', { timeZone: 'Europe/Berlin' });
  const dayLabel = (key) => {
    const today = new Date().toLocaleDateString('en-CA', { timeZone: 'Europe/Berlin' });
    const y = new Date(Date.now() - 864e5).toLocaleDateString('en-CA', { timeZone: 'Europe/Berlin' });
    if (key === today) return 'Today';
    if (key === y) return 'Yesterday';
    return new Date(key + 'T12:00:00').toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
  };
  const ago = (iso) => {
    const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
    if (m < 60) return `${Math.max(m, 1)} min ago`;
    const h = Math.round(m / 60);
    if (h < 24) return `${h} h ago`;
    return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  };

  function start() {
    const panel = document.getElementById('panel-news');
    if (!panel) return;
    const feed = /^[\w-]+$/.test(panel.dataset.feed || '') ? panel.dataset.feed : 'news';
    const SOURCE = sourceFor(feed);
    const intro = panel.dataset.lede || 'German battery storage news from the regulator, trade press, developers, utilities, optimisers and banks';
    const style = document.createElement('style'); style.textContent = css; document.head.appendChild(style);
    const lede = document.getElementById('news-lede');
    const list = document.getElementById('news-list');
    const more = document.getElementById('news-more');
    const sel = document.getElementById('news-company');
    const q = document.getElementById('news-q');
    const state = { cat: 'all', days: '30', company: '', q: '', shown: PAGE };
    let items = [], dupes = new Map();

    function seg(id, key) {
      const el = document.getElementById(id);
      el.addEventListener('click', (e) => {
        const b = e.target.closest('button'); if (!b) return;
        el.querySelectorAll('button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
        state[key] = b.dataset.v; state.shown = PAGE; render();
      });
    }
    seg('news-seg-cat', 'cat');
    seg('news-seg-days', 'days');
    sel.addEventListener('change', () => { state.company = sel.value; state.shown = PAGE; render(); });
    let qt; q.addEventListener('input', () => { clearTimeout(qt); qt = setTimeout(() => { state.q = q.value.trim().toLowerCase(); state.shown = PAGE; render(); }, 150); });
    more.addEventListener('click', () => { state.shown += PAGE; render(); });
    list.addEventListener('click', (e) => {
      const c = e.target.closest('.news-chip'); if (!c) return;
      sel.value = c.dataset.company; state.company = c.dataset.company; state.shown = PAGE; render();
      panel.scrollIntoView({ behavior: 'smooth', block: 'start' });
    });

    function matches(it) {
      if (state.cat !== 'all') {
        const want = CATS[state.cat] && feed === 'news' ? CATS[state.cat] : state.cat.split('|');
        if (!it.categories.some((c) => want.includes(c))) return false;
      }
      if (state.days !== 'all' && Date.now() - Date.parse(it.date) > +state.days * 864e5) return false;
      if (state.company && !it.tags.includes(state.company)) return false;
      if (state.q && !`${it.title} ${it.source} ${it.tags.join(' ')}`.toLowerCase().includes(state.q)) return false;
      return true;
    }

    function row(it) {
      const chips = it.tags.map((t) => `<button type="button" class="news-chip" data-company="${esc(t)}" title="Show only ${esc(t)}">${esc(t)}</button>`).join('');
      const cat = it.categories.filter((c) => c !== 'Market').slice(0, 2).join(' · ');
      const also = (dupes.get(it.id) || []).filter((d) => d.source && d.source !== it.source);
      const alsoHtml = also.length ? `<div class="news-also">Also: ${also.slice(0, 4).map((d) => `<a href="${esc(safeUrl(d.url))}" target="_blank" rel="noopener">${esc(d.source)}</a>`).join(', ')}${also.length > 4 ? ` and ${also.length - 4} more` : ''}</div>` : '';
      return `<div class="news-item">
        <a class="news-t" href="${esc(safeUrl(it.url))}" target="_blank" rel="noopener">${esc(it.title)}</a>
        <div class="news-meta"><span>${esc(it.source || 'Unknown source')}</span><span>${ago(it.date)}</span>${cat ? `<span class="news-cat">${esc(cat)}</span>` : ''}${chips}</div>
        ${alsoHtml}</div>`;
    }

    function render() {
      const hits = items.filter(matches);
      const page = hits.slice(0, state.shown);
      let html = '', last = '';
      for (const it of page) {
        const k = dayKey(it.date);
        if (k !== last) { html += `<h3 class="news-day">${dayLabel(k)}</h3>`; last = k; }
        html += row(it);
      }
      list.innerHTML = html || '<p class="news-empty">No news matches these filters.</p>';
      more.hidden = hits.length <= state.shown;
      more.textContent = `Show more (${hits.length - state.shown} left)`;
    }

    fetch(SOURCE, { cache: 'no-cache' })
      .then((r) => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then((d) => {
        const all = (d.items || []).filter((it) => it.title && it.date);
        dupes = new Map();
        all.forEach((it) => { if (it.dupe_of) { if (!dupes.has(it.dupe_of)) dupes.set(it.dupe_of, []); dupes.get(it.dupe_of).push(it); } });
        items = all.filter((it) => !it.dupe_of).sort((a, b) => b.date.localeCompare(a.date));
        // companies seen, most mentioned first
        const n = new Map();
        items.forEach((it) => it.tags.forEach((t) => n.set(t, (n.get(t) || 0) + 1)));
        [...n].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).forEach(([t, c]) => {
          const o = document.createElement('option'); o.value = t; o.textContent = `${t} (${c})`; sel.appendChild(o);
        });
        const wk = items.filter((it) => Date.now() - Date.parse(it.date) < 7 * 864e5).length;
        lede.innerHTML = `${esc(intro)}: <b>${wk} stories</b> in the last 7 days. Updated every 3 hours, last ${esc(ago(d.updated))}` +
          (d.sources_total ? ` (${d.sources_ok} of ${d.sources_total} sources answered).` : '.');
        render();
      })
      .catch((e) => {
        lede.textContent = `The news could not be loaded (${e.message}). If the feed was just set up, it appears after its first run.`;
      });
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
