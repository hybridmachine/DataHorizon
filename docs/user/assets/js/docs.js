/* SPDX-License-Identifier: GPL-3.0-only */
/* DataHorizon User Documentation — Zero-Dependency Client Interactivity */
(() => {
  'use strict';

  const STORAGE_KEY = 'color-scheme';
  const rootPrefix = document.documentElement.dataset.root || './';

  /* ---------- 1. Two-state dark mode toggle (Modern Web Guidance) ---------- */
  const metaScheme = document.querySelector('meta[name="color-scheme"]');
  const themeBtn = document.getElementById('theme-toggle');

  function systemScheme() {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }

  function currentStoredScheme() {
    try {
      const v = localStorage.getItem(STORAGE_KEY);
      return (v === 'light' || v === 'dark') ? v : null;
    } catch (_) {
      return null;
    }
  }

  function applySchemeMeta(value) {
    if (metaScheme) metaScheme.content = value || 'light dark';
  }

  if (themeBtn) {
    themeBtn.addEventListener('click', () => {
      const sys = systemScheme();
      const rendered = currentStoredScheme() || sys;
      const target = rendered === 'dark' ? 'light' : 'dark';
      try {
        if (target === sys) {
          localStorage.removeItem(STORAGE_KEY);
          applySchemeMeta('light dark');
        } else {
          localStorage.setItem(STORAGE_KEY, target);
          applySchemeMeta(target);
        }
      } catch (_) {
        applySchemeMeta(target);
      }
    });
  }

  window.addEventListener('storage', (e) => {
    if (e.key === STORAGE_KEY) {
      applySchemeMeta(e.newValue === 'light' || e.newValue === 'dark' ? e.newValue : 'light dark');
    }
  });

  /* ---------- 2. Native <dialog> light-dismiss fallback (Safari) ---------- */
  if (!('closedBy' in HTMLDialogElement.prototype)) {
    const isOutside = (e, dlg) => {
      const r = dlg.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    for (const dlg of document.querySelectorAll('dialog[closedby="any"]')) {
      let downOutside = false;
      dlg.addEventListener('pointerdown', (e) => { downOutside = isOutside(e, dlg); });
      dlg.addEventListener('pointerup', (e) => {
        if (downOutside && isOutside(e, dlg)) dlg.close();
      });
    }
  }

  /* ---------- 3. Mobile navigation drawer ---------- */
  const mobileBtn = document.getElementById('mobile-menu-btn');
  const mobileDlg = document.getElementById('mobile-nav-dialog');
  if (mobileBtn && mobileDlg) {
    mobileBtn.addEventListener('click', () => {
      mobileDlg.showModal();
      mobileBtn.setAttribute('aria-expanded', 'true');
    });
    mobileDlg.addEventListener('close', () => {
      mobileDlg.returnValue = '';
      mobileBtn.setAttribute('aria-expanded', 'false');
    });
  }

  /* ---------- 4. Instant client-side Search modal (works on HTTP & file://) ---------- */
  const searchBtn = document.getElementById('search-trigger');
  const searchDlg = document.getElementById('search-dialog');
  const searchInput = document.getElementById('search-input');
  const searchResults = document.getElementById('search-results');
  let selectedIdx = -1;

  function getSearchItems() {
    return Array.isArray(window.DH_SEARCH_INDEX) ? window.DH_SEARCH_INDEX : [];
  }

  function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[c]));
  }

  function scoreItem(item, terms) {
    const title = (item.title || '').toLowerCase();
    const section = (item.section || '').toLowerCase();
    const text = (item.text || '').toLowerCase();
    let score = 0;
    for (const t of terms) {
      if (title === t) score += 80;
      else if (title.startsWith(t)) score += 40;
      else if (title.includes(t)) score += 24;
      else if (section.includes(t)) score += 8;
      else if (text.includes(t)) score += 5;
      else return 0;
    }
    return score;
  }

  function renderSearch(query) {
    if (!searchResults) return;
    const q = query.trim().toLowerCase();
    const items = getSearchItems();
    selectedIdx = -1;

    if (!q) {
      const quick = items.filter((i) => i.kind === 'page').slice(0, 8);
      searchResults.innerHTML = quick.map((item) =>
        `<a class="search-result" href="${escapeHtml(rootPrefix + item.url)}">
          <div class="search-result-top">
            <span class="search-result-title">${escapeHtml(item.title)}</span>
            <span class="search-result-section">${escapeHtml(item.section)}</span>
          </div>
          <div class="search-result-snippet">${escapeHtml(item.summary || '')}</div>
        </a>`
      ).join('');
      return;
    }

    const terms = q.split(/\s+/).filter(Boolean);
    const matches = [];
    for (const item of items) {
      const s = scoreItem(item, terms);
      if (s > 0) matches.push({ item, s });
    }
    matches.sort((a, b) => b.s - a.s);
    const top = matches.slice(0, 20);

    if (!top.length) {
      searchResults.innerHTML = `<div class="search-empty">No matching guides, functions, CLI commands, or REST routes for “${escapeHtml(query)}”.</div>`;
      return;
    }

    searchResults.innerHTML = top.map(({ item }) =>
      `<a class="search-result" href="${escapeHtml(rootPrefix + item.url)}">
        <div class="search-result-top">
          <span class="search-result-title">${escapeHtml(item.title)}</span>
          <span class="search-result-section">${escapeHtml(item.section)}</span>
        </div>
        <div class="search-result-snippet">${escapeHtml(item.summary || '')}</div>
      </a>`
    ).join('');
  }

  function openSearch() {
    if (!searchDlg) return;
    searchDlg.showModal();
    if (searchInput) {
      searchInput.focus();
      searchInput.select();
      renderSearch(searchInput.value);
    }
  }

  if (searchBtn && searchDlg) {
    searchBtn.addEventListener('click', openSearch);
    searchDlg.addEventListener('close', () => { searchDlg.returnValue = ''; });
  }

  if (searchInput && searchResults) {
    searchInput.addEventListener('input', () => renderSearch(searchInput.value));
    searchInput.addEventListener('keydown', (e) => {
      const links = Array.from(searchResults.querySelectorAll('.search-result'));
      if (!links.length) return;
      if (e.key === 'ArrowDown') {
        e.preventDefault();
        selectedIdx = (selectedIdx + 1) % links.length;
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        selectedIdx = (selectedIdx - 1 + links.length) % links.length;
      } else if (e.key === 'Enter' && selectedIdx >= 0) {
        e.preventDefault();
        links[selectedIdx].click();
        return;
      } else {
        return;
      }
      links.forEach((el, i) => el.classList.toggle('selected', i === selectedIdx));
      links[selectedIdx].scrollIntoView({ block: 'nearest' });
    });
  }

  document.addEventListener('keydown', (e) => {
    const tag = (e.target && e.target.tagName) || '';
    const typing = tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || (e.target && e.target.isContentEditable);
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      if (searchDlg && searchDlg.open) searchDlg.close();
      else openSearch();
    } else if (!typing && e.key === '/' && searchDlg && !searchDlg.open) {
      e.preventDefault();
      openSearch();
    }
  });

  /* ---------- 5. Synced Tabs (OS / Interface switchers) ---------- */
  function activateTabGroup(group, label) {
    const btns = Array.from(group.querySelectorAll(':scope > .tabs-bar > .tab-btn'));
    const panels = Array.from(group.querySelectorAll(':scope > .tab-panel'));
    const idx = btns.findIndex((b) => b.dataset.tab === label);
    if (idx < 0) return;
    btns.forEach((b, i) => b.setAttribute('aria-selected', i === idx ? 'true' : 'false'));
    panels.forEach((p, i) => { p.hidden = i !== idx; });
  }

  for (const group of document.querySelectorAll('.tabs')) {
    const syncKey = group.dataset.sync || '';
    for (const btn of group.querySelectorAll(':scope > .tabs-bar > .tab-btn')) {
      btn.addEventListener('click', () => {
        const label = btn.dataset.tab;
        if (syncKey) {
          for (const g of document.querySelectorAll(`.tabs[data-sync="${CSS.escape(syncKey)}"]`)) {
            activateTabGroup(g, label);
          }
        } else {
          activateTabGroup(group, label);
        }
      });
    }
  }

  /* ---------- 6. Code Copy Buttons ---------- */
  for (const btn of document.querySelectorAll('.copy-btn')) {
    btn.addEventListener('click', async () => {
      const pre = btn.closest('.code-block')?.querySelector('pre');
      if (!pre) return;
      const text = pre.textContent || '';
      try {
        await navigator.clipboard.writeText(text);
        btn.textContent = 'Copied';
        btn.classList.add('copied');
        setTimeout(() => { btn.textContent = 'Copy'; btn.classList.remove('copied'); }, 1500);
      } catch (_) {
        const range = document.createRange();
        range.selectNodeContents(pre);
        const sel = window.getSelection();
        sel.removeAllRanges();
        sel.addRange(range);
        btn.textContent = 'Selected';
        setTimeout(() => { btn.textContent = 'Copy'; }, 1500);
      }
    });
  }

  /* ---------- 7. Interactive Reference Filters (Functions / CLI / REST) ---------- */
  const filterRoot = document.querySelector('[data-filter-root]');
  if (filterRoot) {
    const input = filterRoot.querySelector('[data-filter-input]');
    const countEl = filterRoot.querySelector('[data-filter-count]');
    const pills = Array.from(filterRoot.querySelectorAll('[data-filter-cat]'));
    const cards = Array.from(filterRoot.querySelectorAll('[data-filter-item]'));
    let activeCat = 'all';

    function applyFilter() {
      const q = (input ? input.value : '').trim().toLowerCase();
      let visible = 0;
      for (const card of cards) {
        const cat = (card.dataset.cat || '').toLowerCase();
        const hay = (card.dataset.search || '').toLowerCase();
        const catOk = activeCat === 'all' || cat === activeCat;
        const textOk = !q || hay.includes(q);
        const show = catOk && textOk;
        card.hidden = !show;
        if (show) visible++;
      }
      if (countEl) {
        countEl.textContent = `Showing ${visible} of ${cards.length}`;
      }
    }

    if (input) input.addEventListener('input', applyFilter);
    for (const pill of pills) {
      pill.addEventListener('click', () => {
        activeCat = (pill.dataset.filterCat || 'all').toLowerCase();
        pills.forEach((p) => p.classList.toggle('active', p === pill));
        applyFilter();
      });
    }
    applyFilter();
  }

  /* ---------- 8. Right-Sidebar TOC Scroll Spy ---------- */
  const tocLinks = Array.from(document.querySelectorAll('.toc-list a'));
  if (tocLinks.length && 'IntersectionObserver' in window) {
    const map = new Map();
    for (const a of tocLinks) {
      const id = (a.getAttribute('href') || '').slice(1);
      const target = id ? document.getElementById(id) : null;
      if (target) map.set(target, a);
    }
    const io = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          tocLinks.forEach((a) => a.classList.remove('active'));
          const link = map.get(entry.target);
          if (link) link.classList.add('active');
        }
      }
    }, { rootMargin: '-72px 0px -70% 0px', threshold: 0 });
    for (const el of map.keys()) io.observe(el);
  }
})();
