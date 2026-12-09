(() => {
    const body = document.body;
    const collapseBtn = document.getElementById('nav-collapse');

    // ---- sidebar: collapse on desktop (remembered) ----
    try { if (localStorage.getItem('hvr-nav') === 'collapsed') body.classList.add('nav-collapsed'); } catch {}

    function syncNavigationToggle() {
        const collapsed = body.classList.contains('nav-collapsed');
        collapseBtn?.setAttribute('aria-expanded', String(!collapsed));
        collapseBtn?.setAttribute('aria-label', collapsed ? 'Expand navigation' : 'Collapse navigation');
        collapseBtn?.setAttribute('title', collapsed ? 'Expand navigation' : 'Collapse navigation');
    }
    syncNavigationToggle();

    collapseBtn?.addEventListener('click', () => {
        const on = body.classList.toggle('nav-collapsed');
        try { localStorage.setItem('hvr-nav', on ? 'collapsed' : 'open'); } catch {}
        syncNavigationToggle();
    });

    const primaryNavigation = document.querySelector('.primary-navigation');
    function revealActiveNavigation() {
        if (!primaryNavigation || !window.matchMedia('(max-width: 900px)').matches) return;
        const activeLink = primaryNavigation.querySelector('.nav-link[aria-current="page"]');
        if (!activeLink) return;
        const navBounds = primaryNavigation.getBoundingClientRect();
        const linkBounds = activeLink.getBoundingClientRect();
        if (linkBounds.left < navBounds.left) {
            primaryNavigation.scrollLeft -= navBounds.left - linkBounds.left;
        } else if (linkBounds.right > navBounds.right) {
            primaryNavigation.scrollLeft += linkBounds.right - navBounds.right;
        }
    }
    requestAnimationFrame(revealActiveNavigation);
    window.addEventListener('resize', revealActiveNavigation);

    // ---- admin workspace tabs ----------------------------------------
    document.querySelectorAll('.admin-tabs').forEach(tablist => {
        const tabs = [...tablist.querySelectorAll('[data-admin-tab]')];
        const panels = [...document.querySelectorAll('[data-admin-panel]')];
        function activate(tab, moveFocus = false) {
            const selected = tab.dataset.adminTab;
            tabs.forEach(item => {
                const active = item === tab;
                item.setAttribute('aria-selected', String(active));
                item.tabIndex = active ? 0 : -1;
            });
            panels.forEach(panel => {
                panel.hidden = panel.dataset.adminPanel !== selected;
            });
            try { localStorage.setItem('hvr-admin-tab', selected); } catch {}
            if (moveFocus) tab.focus();
        }
        tabs.forEach((tab, index) => {
            tab.addEventListener('click', () => activate(tab));
            tab.addEventListener('keydown', event => {
                let nextIndex;
                if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
                else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
                else if (event.key === 'Home') nextIndex = 0;
                else if (event.key === 'End') nextIndex = tabs.length - 1;
                else return;
                event.preventDefault();
                activate(tabs[nextIndex], true);
            });
        });
        let remembered;
        try { remembered = localStorage.getItem('hvr-admin-tab'); } catch {}
        const initial = tabs.find(tab => tab.dataset.adminTab === remembered)
            || tabs.find(tab => tab.getAttribute('aria-selected') === 'true')
            || tabs[0];
        if (initial) activate(initial);
    });

    // ---- flash messages fade away ----
    document.querySelectorAll('.flash').forEach(el => setTimeout(() => el.remove(), 7000));

    // ---- rooms page: search + status filter ----
    const search = document.getElementById('room-filter');
    const statusSel = document.getElementById('status-filter');
    const table = document.getElementById('rooms-table');
    function filterRooms() {
        const q = (search?.value || '').trim().toLowerCase();
        const st = statusSel?.value || '';
        table.querySelectorAll('tbody tr[data-status]').forEach(tr => {
            const okText = !q || tr.textContent.toLowerCase().includes(q);
            const okStatus = !st || tr.dataset.status === st;
            tr.hidden = !(okText && okStatus);
        });
    }
    if (table) { search?.addEventListener('input', filterRooms); statusSel?.addEventListener('change', filterRooms); }

    // ---- schedule page: show only rooms with something to do ----
    const pending = document.getElementById('pending-filter');
    pending?.addEventListener('change', () => {
        document.querySelectorAll('#schedule-table tbody tr[data-pending]').forEach(tr => {
            tr.hidden = pending.value === 'pending' && tr.dataset.pending !== 'yes';
        });
    });

    // ---- reports page: add the date range to the download links ----
    document.querySelectorAll('.export-form').forEach(form => {
        form.querySelectorAll('a[data-fmt]').forEach(a => {
            const base = a.getAttribute('href');
            a.addEventListener('click', () => {
                const p = new URLSearchParams();
                const from = form.querySelector('[name=from]')?.value;
                const to = form.querySelector('[name=to]')?.value;
                if (from) p.set('from', from);
                if (to) p.set('to', to);
                a.setAttribute('href', base + (p.toString() ? '?' + p : ''));
            });
        });
    });
})();
