/* GODS PLAN ESPORTS - site behaviour (CSP-safe: no inline scripts) */
(function () {
  const root = document.documentElement;
  const saved = localStorage.getItem('gp-theme');
  if (saved) root.setAttribute('data-theme', saved);

  document.addEventListener('DOMContentLoaded', () => {
    // theme toggle
    const tbtn = document.getElementById('themeToggle');
    const syncIcon = () => { if (tbtn) tbtn.innerHTML = root.getAttribute('data-theme') === 'light' ? '<i class="fa-solid fa-moon"></i>' : '<i class="fa-solid fa-sun"></i>'; };
    syncIcon();
    if (tbtn) tbtn.addEventListener('click', () => {
      const next = root.getAttribute('data-theme') === 'light' ? 'dark' : 'light';
      root.setAttribute('data-theme', next); localStorage.setItem('gp-theme', next); syncIcon();
    });

    // toasts from flashed messages
    const stack = document.getElementById('toastStack');
    document.querySelectorAll('[data-flash]').forEach(el => toast(el.dataset.flash, el.dataset.cat));
    function toast(msg, cat) {
      if (!stack) return;
      const d = document.createElement('div');
      d.className = 'gp-toast ' + (cat || 'info'); d.setAttribute('role', 'status');
      const span = document.createElement('span'); span.textContent = msg;
      const b = document.createElement('button'); b.setAttribute('aria-label', 'Dismiss'); b.innerHTML = '&times;';
      b.onclick = () => d.remove(); d.append(span, b); stack.appendChild(d);
      setTimeout(() => d.remove(), 7000);
    }
    window.gpToast = toast;

    // confirmation modal for [data-confirm]
    const modalEl = document.getElementById('confirmModal');
    if (modalEl && window.bootstrap) {
      const modal = new bootstrap.Modal(modalEl); let pending = null;
      document.addEventListener('submit', e => {
        const f = e.target; const msg = f.dataset && f.dataset.confirm;
        if (msg && !f.dataset.confirmed) {
          e.preventDefault(); pending = f; document.getElementById('confirmText').textContent = msg; modal.show();
        }
      });
      document.getElementById('confirmYes').addEventListener('click', () => { if (pending) { pending.dataset.confirmed = '1'; modal.hide(); pending.requestSubmit(); } });
    }

    // countdowns
    document.querySelectorAll('[data-countdown]').forEach(el => {
      const target = new Date(el.dataset.countdown).getTime();
      const label = el.dataset.done || 'Started';
      const tick = () => {
        const diff = target - Date.now();
        if (isNaN(target)) return;
        if (diff <= 0) { el.innerHTML = '<span class="pill">' + label + '</span>'; return clearInterval(iv); }
        const d = Math.floor(diff / 864e5), h = Math.floor(diff % 864e5 / 36e5), m = Math.floor(diff % 36e5 / 6e4), s = Math.floor(diff % 6e4 / 1e3);
        el.innerHTML = [['Days', d], ['Hrs', h], ['Min', m], ['Sec', s]].map(([l, v]) => `<div><b>${String(v).padStart(2, '0')}</b><small>${l}</small></div>`).join('');
      };
      tick(); const iv = setInterval(tick, 1000);
    });

    // local-time display for [data-utc]
    document.querySelectorAll('[data-utc]').forEach(el => {
      const d = new Date(el.dataset.utc); if (!isNaN(d)) el.textContent = d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
    });

    // animated counters + GSAP hero
    if (window.gsap) {
      const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
      if (!reduce) {
        gsap.from('.hero-anim', { y: 36, opacity: 0, duration: .8, stagger: .12, ease: 'power3.out' });
        gsap.from('.lobby', { x: 50, opacity: 0, duration: .9, delay: .35, ease: 'power3.out' });
      }
      document.querySelectorAll('[data-count]').forEach(el => {
        const end = parseInt(el.dataset.count || '0', 10); const prefix = el.dataset.prefix || '';
        if (reduce || !end) { el.textContent = prefix + end.toLocaleString('en-IN'); return; }
        const o = { v: 0 };
        gsap.to(o, { v: end, duration: 1.6, ease: 'power2.out', onUpdate: () => el.textContent = prefix + Math.round(o.v).toLocaleString('en-IN') });
      });
    } else {
      document.querySelectorAll('[data-count]').forEach(el => el.textContent = (el.dataset.prefix || '') + parseInt(el.dataset.count || '0', 10).toLocaleString('en-IN'));
    }

    // live activity feed + notifications poll
    const feed = document.getElementById('liveFeed');
    const icons = { join: 'fa-user-plus', result: 'fa-flag-checkered', news: 'fa-bullhorn' };
    function loadFeed() {
      fetch('/api/activity').then(r => r.json()).then(items => {
        feed.innerHTML = '';
        if (!items.length) { feed.innerHTML = '<p class="muted mb-0">Nothing yet. Be the first to register.</p>'; return; }
        items.forEach(i => {
          const d = document.createElement('div'); d.className = 'feed-item';
          const ic = document.createElement('i'); ic.className = 'fa-solid ' + (icons[i.kind] || 'fa-bolt');
          const t = document.createElement('span'); t.textContent = i.text; d.append(ic, t); feed.appendChild(d);
        });
      }).catch(() => { feed.innerHTML = '<p class="muted mb-0">Feed unavailable.</p>'; });
    }
    if (feed) { loadFeed(); setInterval(loadFeed, 30000); }

    // copy buttons
    document.querySelectorAll('[data-copy]').forEach(b => b.addEventListener('click', () => {
      navigator.clipboard.writeText(b.dataset.copy).then(() => toast('Copied to clipboard', 'success'));
    }));

    // chart.js helpers: <canvas data-chart="id"> + <script type="application/json" id="id">
    if (window.Chart) {
      Chart.defaults.color = '#a3a3b8'; Chart.defaults.borderColor = 'rgba(255,255,255,.08)'; Chart.defaults.font.family = 'Barlow';
      document.querySelectorAll('canvas[data-chart]').forEach(cv => {
        const src = document.getElementById(cv.dataset.chart); if (!src) return;
        const cfg = JSON.parse(src.textContent);
        (cfg.data.datasets || []).forEach((ds, i) => {
          const pal = ['#ff2d4a', '#8b5cf6', '#2ee59d', '#ffb020'];
          ds.backgroundColor = ds.backgroundColor || pal[i % 4]; ds.borderColor = ds.borderColor || pal[i % 4];
        });
        cfg.options = Object.assign({ responsive: true, maintainAspectRatio: false }, cfg.options || {});
        new Chart(cv, cfg);
      });
      const ajax = document.querySelector('canvas[data-chart-url]');
      if (ajax) fetch(ajax.dataset.chartUrl).then(r => r.json()).then(d => {
        new Chart(ajax, { type: 'line', data: { labels: d.labels, datasets: [
          { label: 'Registrations', data: d.registrations, borderColor: '#ff2d4a', backgroundColor: 'rgba(255,45,74,.15)', fill: true, tension: .35 },
          { label: 'New users', data: d.users, borderColor: '#8b5cf6', tension: .35 },
          { label: 'Revenue (Rs)', data: d.revenue, borderColor: '#2ee59d', tension: .35, yAxisID: 'y1' }] },
          options: { responsive: true, maintainAspectRatio: false, scales: { y1: { position: 'right', grid: { display: false } } } } });
      });
    }

    // PWA
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});
    let deferred; const ib = document.getElementById('installBtn');
    window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); deferred = e; if (ib) ib.classList.remove('d-none'); });
    if (ib) ib.addEventListener('click', async () => { if (deferred) { deferred.prompt(); deferred = null; ib.classList.add('d-none'); } });

    // file preview + submit lock
    document.querySelectorAll('form[data-lock]').forEach(f => f.addEventListener('submit', () => {
      f.querySelectorAll('button[type=submit]').forEach(b => { setTimeout(() => b.disabled = true, 10); });
    }));
  });
})();
