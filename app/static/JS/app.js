(() => {
    const body = document.body;
    const fullscreenToggle = document.getElementById('fullscreen-toggle');
    const fullscreenIcon = document.getElementById('fullscreen-icon');
    let fullscreenView = false;
    try { fullscreenView = localStorage.getItem('hvr-fullscreen') === 'true'; } catch {}

    function syncFullscreenView() {
        body.classList.toggle('app-fullscreen', fullscreenView);
        fullscreenToggle?.setAttribute('aria-pressed', String(fullscreenView));
        fullscreenToggle?.setAttribute('aria-label', fullscreenView ? 'Exit fullscreen view' : 'Enter fullscreen view');
        fullscreenToggle?.setAttribute('title', fullscreenView ? 'Exit fullscreen view' : 'Enter fullscreen view');
        fullscreenIcon?.setAttribute('href', fullscreenView ? '#i-shrink' : '#i-expand');
    }
    syncFullscreenView();
    fullscreenToggle?.addEventListener('click', () => {
        fullscreenView = !fullscreenView;
        try { localStorage.setItem('hvr-fullscreen', String(fullscreenView)); } catch {}
        syncFullscreenView();
        if (fullscreenView && document.documentElement.requestFullscreen) {
            document.documentElement.requestFullscreen().catch(error => {
                console.warn('Native fullscreen could not be activated; keeping the fullscreen layout.', error);
            });
        } else if (!fullscreenView && document.fullscreenElement) {
            document.exitFullscreen().catch(error => {
                console.warn('Native fullscreen could not be closed.', error);
            });
        }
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

    // ---- user editor dialog ------------------------------------------
    const userModal = document.getElementById('user-modal');
    document.querySelectorAll('[data-open-user-modal]').forEach(button => {
        button.addEventListener('click', () => userModal?.showModal());
    });
    document.querySelectorAll('[data-close-user-modal]').forEach(button => {
        button.addEventListener('click', () => userModal?.close());
    });
    if (userModal?.dataset.open === 'true') userModal.showModal();
    userModal?.addEventListener('click', event => {
        if (event.target === userModal) userModal.close();
    });

    // ---- anchored page popups ----------------------------------------
    let activePopup = null;
    function closePopup(returnFocus = false) {
        if (!activePopup) return;
        const { popup, trigger } = activePopup;
        popup.hidden = true;
        popup.style.removeProperty('left');
        popup.style.removeProperty('top');
        popup.style.removeProperty('visibility');
        trigger.setAttribute('aria-expanded', 'false');
        activePopup = null;
        if (popup.id === 'schedule-search-popup' && scheduleSearch) {
            scheduleSearch.value = '';
            filterSchedule();
        }
        if (returnFocus) trigger.focus();
    }

    function positionPopup(popup, trigger) {
        const triggerRect = trigger.getBoundingClientRect();
        const popupRect = popup.getBoundingClientRect();
        const gutter = 12;
        const left = Math.max(gutter, Math.min(
            triggerRect.right - popupRect.width,
            window.innerWidth - popupRect.width - gutter
        ));
        const below = triggerRect.bottom + 8;
        const top = below + popupRect.height <= window.innerHeight - gutter
            ? below
            : Math.max(gutter, triggerRect.top - popupRect.height - 8);
        popup.style.left = `${left}px`;
        popup.style.top = `${top}px`;
    }

    document.querySelectorAll('[data-popup-trigger]').forEach(trigger => {
        trigger.addEventListener('click', () => {
            const popup = document.getElementById(trigger.dataset.popupTrigger);
            if (!popup) return;
            if (activePopup?.popup === popup) {
                closePopup();
                return;
            }
            closePopup();
            document.body.append(popup);
            popup.hidden = false;
            popup.style.visibility = 'hidden';
            positionPopup(popup, trigger);
            popup.style.removeProperty('visibility');
            trigger.setAttribute('aria-expanded', 'true');
            activePopup = { popup, trigger };
            popup.querySelector('input, select, textarea')?.focus();
        });
    });
    document.querySelectorAll('[data-dialog-close]').forEach(button => {
        button.addEventListener('click', () => button.closest('dialog')?.close());
    });
    document.querySelectorAll('dialog[data-app-dialog]').forEach(dialog => {
        if (dialog.dataset.open === 'true') dialog.showModal();
        dialog.addEventListener('click', event => {
            if (event.target === dialog) dialog.close();
        });
    });
    document.querySelectorAll('[data-popup-close]').forEach(button => {
        button.addEventListener('click', () => closePopup(true));
    });
    document.querySelectorAll('[data-dialog-open]').forEach(button => {
        button.addEventListener('click', () => {
            document.getElementById(button.dataset.dialogOpen)?.showModal();
        });
    });
    document.addEventListener('pointerdown', event => {
        if (!activePopup) return;
        if (!activePopup.popup.contains(event.target) && !activePopup.trigger.contains(event.target)) {
            closePopup();
        }
    });
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && activePopup) closePopup(true);
    });
    window.addEventListener('resize', () => closePopup());
    window.addEventListener('scroll', event => {
        if (activePopup && !activePopup.popup.contains(event.target)) closePopup();
    }, true);

    // ---- room category tabs ------------------------------------------
    const roomTabs = [...document.querySelectorAll('[data-room-category]')];
    const managedRooms = [...document.querySelectorAll('.managed-room-card')];
    const roomCategoryEmpty = document.getElementById('room-category-empty');
    roomTabs.forEach(tab => {
        tab.addEventListener('click', () => {
            const category = tab.dataset.roomCategory;
            let visible = 0;
            roomTabs.forEach(item => item.setAttribute('aria-selected', String(item === tab)));
            managedRooms.forEach(room => {
                const matches = room.dataset.roomCategory === category;
                room.hidden = !matches;
                if (matches) visible += 1;
            });
            if (roomCategoryEmpty) roomCategoryEmpty.hidden = visible > 0 || managedRooms.length === 0;
        });
    });
    roomTabs.find(tab => tab.getAttribute('aria-selected') === 'true')?.click();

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
    const scheduleTable = document.getElementById('schedule-table');
    const scheduleSearch = document.getElementById('schedule-search');
    function filterSchedule() {
        const query = (scheduleSearch?.value || '').trim().toLowerCase();
        const onlyPending = pending?.value === 'pending';
        scheduleTable?.querySelectorAll('tbody tr[data-pending]').forEach(row => {
            const matchesQuery = !query || row.textContent.toLowerCase().includes(query);
            const matchesPending = !onlyPending || row.dataset.pending === 'yes';
            row.hidden = !(matchesQuery && matchesPending);
        });
    }
    pending?.addEventListener('change', filterSchedule);
    scheduleSearch?.addEventListener('input', filterSchedule);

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
