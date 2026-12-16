/* Side column: "Finished lately" (podcast episodes finished on Spotify, logged by .github/workflows/update-podcasts.yml)
   and "On X" (a public X list, loaded only when a visitor clicks).
   The log lives on the podcasts-data branch and is read straight from GitHub, so it shows new
   episodes within minutes without rebuilding the site. On wide screens it sits as a column to the
   right of the page; on narrower screens it appears below the page content. Uses the page's CSS
   variables (--ink, --ink-2, --surface, --rule, --bg). */
(function () {
  const RAW = (() => {
    const owner = location.hostname.endsWith('.github.io') ? location.hostname.split('.')[0] : 'tfridrich';
    const repo = location.hostname.endsWith('.github.io') ? (location.pathname.split('/')[1] || 'commodities') : 'commodities';
    return `https://raw.githubusercontent.com/${owner}/${repo}`;
  })();
  const SOURCE = `${RAW}/podcasts-data/podcasts.json`;
  const SHOW = 25;          // shown at first; "Show more" reveals the rest of the list
  // Public X list shown under the podcasts ("On X"). Nothing is loaded from X until a visitor
  // clicks the button, so no X scripts or cookies reach visitors who don't ask for them.
  const X_LIST = 'https://x.com/i/lists/2133143028328264020';
  const X_LIST_NAME = 'Mining and oil & gas';
  // "Latest news": the newest headlines of the three news feeds (written by the update-news*.yml
  // workflows to the news-data branch), with a link to each full news page.
  const NEWS = [
    { key: 'bess', label: 'BESS', file: 'news', page: 'batteries/#news' },
    { key: 'og', label: 'Oil & gas', file: 'news-oilgas', page: 'upstream/' },
    { key: 'mining', label: 'Mining', file: 'news-mining', page: 'mining/' },
  ];
  const NEWS_SHOW = 12, NEWS_MAX = 40;
  const SITE = (() => {   // the site's root, from this script's own address (…/assets/podcasts.js)
    const me = document.currentScript && document.currentScript.src;
    return me ? new URL('../', me).href : '';
  })();

  const css = `
  .pod-col { max-width: 1120px; margin: 0 auto; padding: 0 var(--gutter, 24px) 56px; box-sizing: border-box; }
  .pod-col h2 { font-size: 13px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--ink-2); margin: 0 0 2px; }
  .pod-col .pod-sub { font-size: 13px; color: var(--ink-2); margin: 0 0 12px; }
  .pod-list { list-style: none; margin: 0; padding: 0; border-top: 2px solid var(--ink); }
  .pod-list li { display: grid; grid-template-columns: 48px 1fr; gap: 10px; padding: 10px 0; border-bottom: 1px solid var(--rule); }
  .pod-list img, .pod-list .pod-noimg { width: 48px; height: 48px; border-radius: 4px; object-fit: cover; background: var(--rule); display: block; }
  .pod-ep { font-size: 14px; font-weight: 560; color: var(--ink); text-decoration: none; line-height: 1.3;
            display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .pod-ep:hover { text-decoration: underline; }
  .pod-show { font-size: 13px; color: var(--ink-2); line-height: 1.3; margin-top: 2px; }
  .pod-show a { color: inherit; text-decoration: none; }
  .pod-meta { font-size: 12px; color: var(--ink-2); margin-top: 4px; display: flex; align-items: center; gap: 8px; }
  .pod-bar { flex: 0 0 56px; height: 4px; border-radius: 2px; background: var(--rule); overflow: hidden; }
  .pod-bar i { display: block; height: 100%; background: var(--ink-2); }
  .pod-now { font-size: 11px; font-weight: 600; color: var(--bg); background: var(--ink); border-radius: 3px; padding: 1px 5px; }
  .pod-empty { font-size: 14px; color: var(--ink-2); padding: 10px 0; }
  .pod-list.pod-short li:nth-child(n+26) { display: none; }
  .nw-row { margin-bottom: 28px; }
  .col-head { background: var(--bg); }
  .nw-tabs { display: flex; gap: 4px; flex-wrap: wrap; margin: 0 0 8px; }
  .nw-tabs button { font: inherit; font-size: 12px; color: var(--ink-2); background: none; border: 1px solid var(--rule); border-radius: 999px; padding: 2px 9px; cursor: pointer; }
  .nw-tabs button[aria-pressed="true"] { color: var(--bg); background: var(--ink); border-color: var(--ink); }
  .nw-list { list-style: none; margin: 0; padding: 0; border-top: 2px solid var(--ink); }
  .nw-list li { padding: 9px 0; border-bottom: 1px solid var(--rule); }
  .nw-list a.nw-t { font-size: 14px; font-weight: 560; color: var(--ink); text-decoration: none; line-height: 1.3;
                    display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
  .nw-list a.nw-t:hover { text-decoration: underline; }
  .nw-meta { font-size: 12px; color: var(--ink-2); margin-top: 3px; }
  .nw-feed { font-size: 10px; font-weight: 600; letter-spacing: .05em; text-transform: uppercase; }
  .nw-all { display: inline-block; font-size: 13px; color: var(--ink-2); margin-top: 8px; }
  .nw-list.nw-short li:nth-child(n+13) { display: none; }
  .x-sec { margin-top: 28px; }
  .x-box { border-top: 2px solid var(--ink); padding-top: 12px; }
  .x-box p { font-size: 13px; color: var(--ink-2); line-height: 1.45; margin: 0 0 10px; }
  .x-load { font: inherit; font-size: 13px; font-weight: 600; color: var(--bg); background: var(--ink); border: 0; border-radius: 4px; padding: 7px 12px; cursor: pointer; }
  .x-open { font-size: 13px; color: var(--ink-2); }
  .pod-more { font: inherit; font-size: 13px; color: var(--ink-2); background: none; border: 0; padding: 8px 0; cursor: pointer; text-decoration: underline; }
  @media (min-width: 1460px) {
    body.has-pod { display: grid; grid-template-columns: minmax(0, 1120px) 268px; justify-content: center; column-gap: 8px; }
    body.has-pod > .wrap { margin: 0; max-width: none; min-width: 0; }
    /* two rows of equal height, news on top and podcasts (with X) below, each scrolling on its own */
    body.has-pod > .pod-col { position: sticky; top: 0; align-self: start; height: 100vh; overflow: hidden;
                              display: flex; flex-direction: column; margin: 0; padding: 32px 0 12px 16px; border-left: 1px solid var(--rule); }
    body.has-pod > .pod-col .col-row { flex: 1 1 0; min-height: 0; overflow-y: auto; padding-right: 8px; margin: 0; scrollbar-width: thin; }
    body.has-pod > .pod-col .col-row + .col-row { border-top: 1px solid var(--rule); margin-top: 14px; padding-top: 14px; }
    body.has-pod > .pod-col .col-head { position: sticky; top: 0; z-index: 1; padding-bottom: 2px; }
  }`;

  const ago = (iso) => {
    const m = Math.round((Date.now() - Date.parse(iso)) / 60000);
    if (m < 60) return m <= 1 ? 'just now' : `${m} min ago`;
    const h = Math.round(m / 60);
    if (h < 24) return `${h} h ago`;
    const d = Math.round(h / 24);
    if (d < 7) return d === 1 ? 'yesterday' : `${d} days ago`;
    return new Date(iso).toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
  };
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const safeUrl = (u) => (/^https:\/\//.test(u || '') ? u : '');

  function row(e) {
    const pct = e.duration_ms ? Math.min(100, Math.round((e.progress_ms / e.duration_ms) * 100)) : 0;
    const mins = e.duration_ms ? Math.round(e.duration_ms / 60000) : null;
    const live = e.playing && Date.now() - Date.parse(e.last_seen) < 25 * 60000;
    const img = safeUrl(e.image) ? `<img src="${esc(e.image)}" alt="" loading="lazy">` : '<span class="pod-noimg"></span>';
    const show = safeUrl(e.show_url) ? `<a href="${esc(e.show_url)}" target="_blank" rel="noopener">${esc(e.show)}</a>` : esc(e.show);
    return `<li>${img}<div>
      <a class="pod-ep" href="${esc(safeUrl(e.url) || '#')}" target="_blank" rel="noopener" title="${esc(e.name)}">${esc(e.name)}</a>
      <div class="pod-show">${show}</div>
      <div class="pod-meta">${live ? '<span class="pod-now">Now</span>' : `<span>${ago(e.last_seen)}</span>`}
        <span class="pod-bar" title="${pct}% listened"><i style="width:${pct}%"></i></span>
        <span>${pct >= 95 ? 'done' : mins ? `${mins} min` : ''}</span></div>
    </div></li>`;
  }

  const released = (d) => (/^\d{4}-\d{2}-\d{2}$/.test(d || '') ? new Date(d + 'T12:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: d.slice(0, 4) === String(new Date().getFullYear()) ? undefined : 'numeric' }) : '');
  function finRow(e) {
    const img = safeUrl(e.image) ? `<img src="${esc(e.image)}" alt="" loading="lazy">` : '<span class="pod-noimg"></span>';
    const show = safeUrl(e.show_url) ? `<a href="${esc(e.show_url)}" target="_blank" rel="noopener">${esc(e.show)}</a>` : esc(e.show);
    const mins = e.duration_ms ? `${Math.round(e.duration_ms / 60000)} min` : '';
    const when = e.noticed ? `finished ${ago(e.noticed)}` : (released(e.release_date) ? `released ${released(e.release_date)}` : '');
    return `<li>${img}<div>
      <a class="pod-ep" href="${esc(safeUrl(e.url) || '#')}" target="_blank" rel="noopener" title="${esc(e.name)}">${esc(e.name)}</a>
      <div class="pod-show">${show}</div>
      <div class="pod-meta"><span>${when}</span>${mins ? `<span>· ${mins}</span>` : ''}</div>
    </div></li>`;
  }

  function loadNews(col) {
    const sec = col.querySelector('.nw-sec'), body = sec.querySelector('.nw-body');
    let all = [], key = 'all';
    const draw = () => {
      const list = (key === 'all' ? all : all.filter((it) => it.feed.key === key)).slice(0, NEWS_MAX);
      if (!list.length) { body.innerHTML = '<p class="pod-empty">No news yet.</p>'; return; }
      const pages = key === 'all' ? NEWS : NEWS.filter((f) => f.key === key);
      body.innerHTML = `<ul class="nw-list nw-short">${list.map((it) => `<li>
          <a class="nw-t" href="${esc(safeUrl(it.url) || '#')}" target="_blank" rel="noopener" title="${esc(it.title)}">${esc(it.title)}</a>
          <div class="nw-meta">${key === 'all' ? `<span class="nw-feed">${esc(it.feed.label)}</span> · ` : ''}${esc(it.source || '')} · ${ago(it.date)}</div></li>`).join('')}</ul>` +
        (list.length > NEWS_SHOW ? `<button type="button" class="pod-more">Show ${list.length - NEWS_SHOW} more</button><br>` : '') +
        pages.map((f) => `<a class="nw-all" href="${esc(SITE + f.page)}">All ${esc(f.label === 'BESS' ? 'BESS' : f.label.toLowerCase())} news →</a>`).join('<br>');
      const more = body.querySelector('.pod-more');
      if (more) more.addEventListener('click', () => { body.querySelector('.nw-list').classList.remove('nw-short'); more.remove(); });
    };
    sec.querySelector('.nw-tabs').addEventListener('click', (e) => {
      const b = e.target.closest('button'); if (!b) return;
      sec.querySelectorAll('.nw-tabs button').forEach((x) => x.setAttribute('aria-pressed', String(x === b)));
      key = b.dataset.k; draw();
    });
    Promise.allSettled(NEWS.map((f) => fetch(`${RAW}/news-data/${f.file}.json`, { cache: 'no-cache' })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((d) => (d.items || []).filter((it) => it.title && it.date && !it.dupe_of && Date.parse(it.date) <= Date.now() + 36e5)
        .sort((a, b) => b.date.localeCompare(a.date)).slice(0, NEWS_MAX).map((it) => ({ ...it, feed: f })))))
      .then((res) => {
        all = res.filter((r) => r.status === 'fulfilled').flatMap((r) => r.value).sort((a, b) => b.date.localeCompare(a.date));
        if (!all.length) { sec.closest('.col-row').remove(); return; }
        draw();
      });
  }

  function mount() {
    const wrap = document.querySelector('body > .wrap');
    if (!wrap) return;
    const style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);
    const col = document.createElement('aside');
    col.className = 'pod-col';
    col.setAttribute('aria-label', 'Podcast episodes finished lately and posts on X');
    col.innerHTML = `<div class="col-row nw-row"><section class="nw-sec"><div class="col-head"><h2>Latest news</h2><p class="pod-sub">Battery storage in Germany, upstream oil &amp; gas and mining</p>
        <div class="nw-tabs" role="group" aria-label="News feed"><button type="button" data-k="all" aria-pressed="true">All</button>${NEWS.map((f) => `<button type="button" data-k="${f.key}" aria-pressed="false">${esc(f.label)}</button>`).join('')}</div></div>
        <div class="nw-body"><p class="pod-empty">Loading…</p></div></section></div>` +
      '<div class="col-row pod-row"><section class="pod-sec"><div class="col-head"><h2>Finished lately</h2><p class="pod-sub">Podcast episodes finished on Spotify</p></div><div class="pod-body"><p class="pod-empty">Loading…</p></div></section>' +
      `<section class="x-sec"><h2>On X</h2><p class="pod-sub">${esc(X_LIST_NAME)}: posts from the people I follow</p>
        <div class="x-box"><p>The posts are loaded from X (X Corp., USA), which then receives your IP address and may set cookies. They load only when you click.</p>
        <button type="button" class="x-load">Show posts from X</button>
        <p style="margin-top:10px"><a class="x-open" href="${X_LIST}" target="_blank" rel="noopener">Open the list on X ↗</a></p></div></section></div>`;
    wrap.after(col);
    document.body.classList.add('has-pod');
    loadNews(col);
    col.querySelector('.x-load').addEventListener('click', () => {
      const box = col.querySelector('.x-box');
      const dark = document.documentElement.dataset.theme === 'dark' ||
        (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
      box.innerHTML = `<a class="twitter-timeline" data-height="640" data-theme="${dark ? 'dark' : 'light'}" data-chrome="noheader nofooter transparent" data-dnt="true" href="${X_LIST.replace('x.com', 'twitter.com')}">Loading posts from X…</a>
        <p style="margin-top:10px"><a class="x-open" href="${X_LIST}" target="_blank" rel="noopener">Open the list on X ↗</a></p>`;
      const sc = document.createElement('script');
      sc.async = true; sc.src = 'https://platform.twitter.com/widgets.js'; sc.charset = 'utf-8';
      document.body.appendChild(sc);
      // X shows nothing to some visitors who aren't logged in: then say so after a while
      setTimeout(() => { if (!box.querySelector('iframe')) box.querySelector('.twitter-timeline').textContent = 'X did not show the posts here (X sometimes hides lists from visitors who are not logged in). Use the link below.'; }, 8000);
    });

    fetch(SOURCE, { cache: 'no-cache' })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((data) => {
        const fin = data.finished || [];
        const body = col.querySelector('.pod-body');
        if (!fin.length) { body.innerHTML = '<p class="pod-empty">No finished episodes yet.</p>'; return; }
        body.innerHTML = `<ul class="pod-list pod-short">${fin.map(finRow).join('')}</ul>` +
          (fin.length > SHOW ? `<button type="button" class="pod-more">Show all ${fin.length}</button>` : '');
        const more = body.querySelector('.pod-more');
        if (more) more.addEventListener('click', () => { body.querySelector('.pod-list').classList.remove('pod-short'); more.remove(); });
      })
      .catch(() => { col.querySelector('.pod-sec').remove(); });   // no podcast log yet: show only the X part
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
