/* "Listening lately" column: the podcast episodes logged by .github/workflows/update-podcasts.yml.
   The log lives on the podcasts-data branch and is read straight from GitHub, so it shows new
   episodes within minutes without rebuilding the site. On wide screens it sits as a column to the
   right of the page; on narrower screens it appears below the page content. Uses the page's CSS
   variables (--ink, --ink-2, --surface, --rule, --bg). */
(function () {
  const SOURCE = (() => {
    const owner = location.hostname.endsWith('.github.io') ? location.hostname.split('.')[0] : 'tfridrich';
    const repo = location.hostname.endsWith('.github.io') ? (location.pathname.split('/')[1] || 'commodities') : 'commodities';
    return `https://raw.githubusercontent.com/${owner}/${repo}/podcasts-data/podcasts.json`;
  })();
  const SHOW = 12;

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
  .pod-list.pod-short li:nth-child(n+6) { display: none; }
  .pod-col h3 { font-size: 12px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--ink-2); margin: 22px 0 6px; }
  .pod-fin { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--ink-2); }
  .pod-fin li { padding: 7px 0; border-bottom: 1px solid var(--rule); }
  .pod-fin .pod-ep { font-size: 13px; font-weight: 520; }
  .pod-fin.pod-short li:nth-child(n+6) { display: none; }
  .pod-more { font: inherit; font-size: 13px; color: var(--ink-2); background: none; border: 0; padding: 8px 0; cursor: pointer; text-decoration: underline; }
  @media (min-width: 1460px) {
    body.has-pod { display: grid; grid-template-columns: minmax(0, 1120px) 268px; justify-content: center; column-gap: 8px; }
    body.has-pod > .wrap { margin: 0; max-width: none; min-width: 0; }
    body.has-pod > .pod-col { position: sticky; top: 0; align-self: start; max-height: 100vh; overflow-y: auto;
                              margin: 0; padding: 48px 8px 24px 16px; border-left: 1px solid var(--rule); }
    .pod-list.pod-short li:nth-child(n+6) { display: grid; }
    .pod-fin.pod-short li:nth-child(n+6) { display: block; }
    .pod-col h3 { font-size: 12px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; color: var(--ink-2); margin: 22px 0 6px; }
  .pod-fin { list-style: none; margin: 0; padding: 0; border-top: 1px solid var(--ink-2); }
  .pod-fin li { padding: 7px 0; border-bottom: 1px solid var(--rule); }
  .pod-fin .pod-ep { font-size: 13px; font-weight: 520; }
  .pod-fin.pod-short li:nth-child(n+6) { display: none; }
  .pod-more { display: none; }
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

  function finRow(e) {
    const show = safeUrl(e.show_url) ? `<a href="${esc(e.show_url)}" target="_blank" rel="noopener">${esc(e.show)}</a>` : esc(e.show);
    const mins = e.duration_ms ? ` · ${Math.round(e.duration_ms / 60000)} min` : '';
    return `<li><a class="pod-ep" href="${esc(safeUrl(e.url) || '#')}" target="_blank" rel="noopener" title="${esc(e.name)}">${esc(e.name)}</a>
      <div class="pod-show">${show}${mins}</div>
      <div class="pod-meta">${e.noticed ? 'finished ' + ago(e.noticed) : 'finished earlier'}</div></li>`;
  }

  function mount() {
    const wrap = document.querySelector('body > .wrap');
    if (!wrap) return;
    const style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);
    const col = document.createElement('aside');
    col.className = 'pod-col';
    col.setAttribute('aria-label', 'Podcasts listened to lately');
    col.innerHTML = '<h2>Listening lately</h2><p class="pod-sub">Podcasts on Spotify</p><div class="pod-body"><p class="pod-empty">Loading…</p></div>';
    wrap.after(col);
    document.body.classList.add('has-pod');

    fetch(SOURCE, { cache: 'no-cache' })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((data) => {
        const eps = (data.episodes || []).slice(0, SHOW);
        const fin = (data.finished || []).slice(0, SHOW);
        const body = col.querySelector('.pod-body');
        if (!eps.length && !fin.length) { body.innerHTML = '<p class="pod-empty">No episodes logged yet.</p>'; return; }
        body.innerHTML = (eps.length ? `<ul class="pod-list pod-short">${eps.map(row).join('')}</ul>` +
          (eps.length > 5 ? '<button type="button" class="pod-more" data-for="pod-list">Show more</button>' : '') : '') +
          (fin.length ? `<h3>Finished</h3><ul class="pod-fin pod-short">${fin.map(finRow).join('')}</ul>` +
          (fin.length > 5 ? '<button type="button" class="pod-more" data-for="pod-fin">Show more</button>' : '') : '');
        body.querySelectorAll('.pod-more').forEach((more) => more.addEventListener('click', () => {
          body.querySelector('.' + more.dataset.for).classList.remove('pod-short'); more.remove(); }));
      })
      .catch(() => { col.remove(); document.body.classList.remove('has-pod'); });   // no log yet: show nothing
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mount);
  else mount();
})();
