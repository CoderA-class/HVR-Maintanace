(() => {
    const dash = document.querySelector('.dash');
    const plan = document.getElementById('plan');
    const modal = document.getElementById('room-modal');
    const warning = document.getElementById('status-warning');
    const floorplanUrls = JSON.parse(dash.dataset.floorplanUrls || '{}');
    const kitchenSvgUrl = dash.dataset.kitchenSvgUrl;
    const editRoomUrl = dash.dataset.editRoomUrl || '';
    const floorSelect = document.getElementById('school-floor-select');
    const areaTabs = [...document.querySelectorAll('[data-area]')];
    const zoomOut = document.getElementById('plan-zoom-out');
    const zoomIn = document.getElementById('plan-zoom-in');
    const zoomReset = document.getElementById('plan-zoom-reset');
    const zoomValue = document.getElementById('plan-zoom-value');
    const zoomViewport = window.matchMedia('(max-width: 900px)');
    const listToggle = document.getElementById('plan-list-toggle');
    const mapToggle = document.getElementById('plan-map-toggle');
    const roomList = document.getElementById('plan-room-list');
    const roomSearch = document.getElementById('room-search-form');
    const roomSearchInput = document.getElementById('room-search-input');
    const roomSearchStatus = document.getElementById('room-search-status');

    const floorMap = JSON.parse(dash.dataset.floors);   // "section|level" -> svg key
    const state = {
        area: 'school',
        floor: floorSelect.value,
    };
    let statuses = {};
    let statusFailed = false;
    let activeView = 'map';
    let statusTimer;
    const svgCache = {};
    let hoverTimer;

    const hoverEdit = editRoomUrl ? document.createElement('a') : null;
    if (hoverEdit) {
        hoverEdit.className = 'room-hover-edit';
        hoverEdit.hidden = true;
        hoverEdit.innerHTML = '<svg aria-hidden="true"><use href="#i-edit"></use></svg>';
        hoverEdit.addEventListener('click', event => event.stopPropagation());
        hoverEdit.addEventListener('pointerenter', () => clearTimeout(hoverTimer));
        hoverEdit.addEventListener('pointerleave', hideRoomEditSoon);
        hoverEdit.addEventListener('focus', () => clearTimeout(hoverTimer));
        hoverEdit.addEventListener('blur', hideRoomEditSoon);
        plan.append(hoverEdit);
    }

    function showRoomEdit(group) {
        if (!hoverEdit) return;
        clearTimeout(hoverTimer);
        const room = group.dataset.room;
        const groupRect = group.getBoundingClientRect();
        const planRect = plan.getBoundingClientRect();
        const buttonSize = 44;
        const left = Math.max(4, Math.min(
            groupRect.right - planRect.left + plan.scrollLeft - buttonSize / 2,
            plan.clientWidth - buttonSize - 4
        ));
        const top = Math.max(4, Math.min(
            groupRect.top - planRect.top + plan.scrollTop - buttonSize / 2,
            plan.clientHeight - buttonSize - 4
        ));
        hoverEdit.href = editRoomUrl.replace('__ROOM__', encodeURIComponent(room));
        const roomName = group.dataset.name || `Room ${room}`;
        hoverEdit.setAttribute('aria-label', `Edit ${roomName} and its inventory`);
        hoverEdit.title = `Edit ${roomName}`;
        hoverEdit.style.left = `${left}px`;
        hoverEdit.style.top = `${top}px`;
        hoverEdit.hidden = false;
        hoverEdit.dataset.room = room;
    }

    function hideRoomEditSoon() {
        if (!hoverEdit) return;
        hoverTimer = setTimeout(() => {
            if (document.activeElement !== hoverEdit) hoverEdit.hidden = true;
        }, 160);
    }

    const floorKey = () => state.area === 'kitchen'
        ? 'kitchen'
        : floorMap[state.floor];

    let zoomLevel = 1;

    function syncZoomControls() {
        const svg = plan.querySelector('.floorplan');
        if (svg) {
            svg.style.width = `${(zoomViewport.matches ? zoomLevel : 1) * 100}%`;
            svg.style.height = 'auto';
        }
        zoomValue.textContent = `${Math.round(zoomLevel * 100)}%`;
        zoomOut.disabled = !svg || zoomLevel <= 1;
        zoomIn.disabled = !svg || zoomLevel >= 2.5;
        zoomReset.disabled = !svg || zoomLevel === 1;
    }

    function setZoom(nextZoom) {
        zoomLevel = Math.max(1, Math.min(2.5, Math.round(nextZoom * 100) / 100));
        syncZoomControls();
    }

    zoomOut.addEventListener('click', () => setZoom(zoomLevel - 0.25));
    zoomIn.addEventListener('click', () => setZoom(zoomLevel + 0.25));
    zoomReset.addEventListener('click', () => {
        setZoom(1);
        plan.scrollLeft = 0;
        plan.scrollTop = 0;
    });
    const activeTouches = new Map();
    let touchGesture = null;
    let suppressRoomClickUntil = 0;
    plan.addEventListener('pointerdown', event => {
        if (event.pointerType !== 'touch') return;
        plan.setPointerCapture(event.pointerId);
        activeTouches.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (activeTouches.size === 1) {
            touchGesture = { kind: 'pan', x: event.clientX, y: event.clientY, left: plan.scrollLeft, top: plan.scrollTop, moved: false };
        } else if (activeTouches.size === 2) {
            const points = [...activeTouches.values()];
            touchGesture = {
                kind: 'pinch',
                distance: Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y),
                zoom: zoomLevel,
            };
        }
    });
    plan.addEventListener('pointermove', event => {
        if (!activeTouches.has(event.pointerId)) return;
        activeTouches.set(event.pointerId, { x: event.clientX, y: event.clientY });
        if (activeTouches.size > 1 && touchGesture?.kind === 'pinch') {
            const points = [...activeTouches.values()];
            const distance = Math.hypot(points[0].x - points[1].x, points[0].y - points[1].y);
            setZoom(touchGesture.zoom * distance / Math.max(touchGesture.distance, 1));
            touchGesture.moved = true;
            event.preventDefault();
        } else if (activeTouches.size === 1 && touchGesture?.kind === 'pan') {
            const dx = event.clientX - touchGesture.x;
            const dy = event.clientY - touchGesture.y;
            if (Math.abs(dx) + Math.abs(dy) > 5) touchGesture.moved = true;
            if (touchGesture.moved) {
                plan.scrollLeft = touchGesture.left - dx;
                plan.scrollTop = touchGesture.top - dy;
                event.preventDefault();
            }
        }
    });
    const finishTouch = event => {
        if (touchGesture?.moved) suppressRoomClickUntil = performance.now() + 500;
        activeTouches.delete(event.pointerId);
        if (activeTouches.size < 2) touchGesture = null;
        if (activeTouches.size === 1) {
            const [point] = activeTouches.values();
            touchGesture = { kind: 'pan', x: point.x, y: point.y, left: plan.scrollLeft, top: plan.scrollTop, moved: false };
        }
    };
    plan.addEventListener('pointerup', finishTouch);
    plan.addEventListener('pointercancel', finishTouch);
    plan.addEventListener('click', event => {
        if (performance.now() < suppressRoomClickUntil) {
            event.preventDefault();
            event.stopImmediatePropagation();
        }
    }, true);
    window.addEventListener('resize', syncZoomControls);

    function createEmptyState(title, message, iconName = 'i-search', compact = false) {
        const empty = document.createElement('div');
        empty.className = `empty-state${compact ? ' empty-state-compact' : ''}`;
        empty.setAttribute('role', 'status');

        const icon = document.createElement('span');
        icon.className = 'empty-state-icon';
        icon.setAttribute('aria-hidden', 'true');
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
        use.setAttribute('href', `#${iconName}`);
        svg.append(use);
        icon.append(svg);

        const copy = document.createElement('div');
        copy.className = 'empty-state-copy';
        const heading = document.createElement('strong');
        heading.textContent = title;
        const description = document.createElement('p');
        description.textContent = message;
        copy.append(heading, description);
        empty.append(icon, copy);
        return empty;
    }

    // ---- floor toggle -------------------------------------------------
    function syncControls() {
        const selectedTab = areaTabs.find(tab => tab.dataset.area === state.area);
        document.querySelector('[data-school-controls]').hidden = state.area === 'kitchen';
        areaTabs.forEach(tab => {
            const selected = tab === selectedTab;
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
        });
        plan.setAttribute('aria-labelledby', selectedTab.id);
        floorSelect.value = state.floor;
    }

    function readHash() {
        const key = location.hash.slice(1);
        if (key === 'kitchen') {
            state.area = 'kitchen';
            return;
        }
        const hit = Object.entries(floorMap).find(([, floorKey]) => floorKey === key);
        if (hit) {
            state.area = 'school';
            state.floor = hit[0];
        }
    }

    async function loadSvg(key) {
        if (!svgCache[key]) {
            const url = key === 'kitchen'
                ? kitchenSvgUrl
                : floorplanUrls[key];
            if (!url) throw new Error('Floorplan not found: ' + key);
            const res = await fetch(url);
            if (!res.ok) throw new Error('Floorplan not found: ' + key);
            svgCache[key] = await res.text();
        }
        return svgCache[key];
    }

    async function render() {
        syncControls();
        plan.hidden = activeView !== 'map';
        roomList.hidden = activeView !== 'list';
        mapToggle.setAttribute('aria-pressed', String(activeView === 'map'));
        listToggle.setAttribute('aria-pressed', String(activeView === 'list'));
        zoomOut.disabled = zoomIn.disabled = zoomReset.disabled = activeView !== 'map';
        if (activeView === 'list') return;
        showPlanSkeleton();
        const key = floorKey();
        if (!key) {
            plan.replaceChildren(createEmptyState(
                'No floorplan available', 'Add active rooms to a floor to show its layout here.', 'i-home', true
            ));
            syncZoomControls();
            return;
        }
        history.replaceState(null, '', location.pathname + '#' + key);   // also drops ?room=
        try {
            plan.innerHTML = await loadSvg(key);
        } catch (e) {
            plan.replaceChildren(createEmptyState(
                'Floorplan unavailable', 'This layout could not be loaded. Try selecting it again.', 'i-home', true
            ));
            window.HVRToast?.('This floorplan could not be loaded. Reconnect and try again.', 'error');
            syncZoomControls();
            return;
        }
        syncZoomControls();
        applyStatuses();
        if (hoverEdit && !plan.contains(hoverEdit)) plan.append(hoverEdit);
        plan.querySelectorAll('.fp-room').forEach(g => {
            g.addEventListener('click', () => openRoom(g.dataset.room));
            if (hoverEdit) {
                g.addEventListener('pointerenter', () => showRoomEdit(g));
                g.addEventListener('pointerleave', hideRoomEditSoon);
                g.addEventListener('focus', () => showRoomEdit(g));
                g.addEventListener('blur', hideRoomEditSoon);
            }
            g.addEventListener('keydown', e => {
                if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openRoom(g.dataset.room);
                }
            });
        });
    }

    function showPlanSkeleton() {
        const skeleton = document.createElement('div');
        skeleton.className = 'skeleton skeleton-floorplan';
        skeleton.setAttribute('role', 'status');
        skeleton.setAttribute('aria-label', 'Loading floorplan');
        plan.replaceChildren(skeleton);
    }

    // A room with no status is "OK", unless the status request itself failed:
    // then show everything as unknown (grey) rather than falsely green.
    const fallbackStatus = () => (statusFailed ? 'stale' : 'ok');

    function applyStatuses() {
        warning.hidden = !statusFailed;
        plan.querySelectorAll('.fp-room').forEach(g => {
            const s = statuses[g.dataset.room] || fallbackStatus();
            g.dataset.status = s;
            const name = g.dataset.name || `Room ${g.dataset.room}`;
            g.setAttribute('aria-label', `${name}, ${LABELS[s] || s}`);
        });
        roomList.querySelectorAll('[data-room]').forEach(button => {
            const status = statuses[button.dataset.room] || fallbackStatus();
            button.dataset.status = status;
            const badge = button.querySelector('.room-list-status');
            if (badge) badge.textContent = LABELS[status] || status;
        });
    }

    async function buildRoomList() {
        const fragment = document.createDocumentFragment();
        const parser = new DOMParser();
        for (const [floor, key] of Object.entries(floorMap)) {
            const section = document.createElement('section');
            section.className = 'room-list-floor';
            const heading = document.createElement('h3');
            heading.textContent = floorSelect.querySelector(`option[value="${CSS.escape(floor)}"]`)?.textContent.trim() || floor;
            section.append(heading);
            const rooms = document.createElement('div');
            rooms.className = 'room-list-items';
            const svg = parser.parseFromString(await loadSvg(key), 'image/svg+xml');
            svg.querySelectorAll('.fp-room[data-room]').forEach(group => {
                const code = group.dataset.room;
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'room-list-item';
                button.dataset.room = code;
                button.dataset.status = statuses[code] || fallbackStatus();
                const cue = document.createElement('span');
                cue.className = 'room-list-cue';
                cue.setAttribute('aria-hidden', 'true');
                const name = document.createElement('span');
                name.className = 'room-list-name';
                name.textContent = group.dataset.name ? `${code} · ${group.dataset.name}` : `Room ${code}`;
                const badge = document.createElement('span');
                badge.className = 'room-list-status';
                badge.textContent = LABELS[button.dataset.status] || button.dataset.status;
                button.append(cue, name, badge);
                button.addEventListener('click', () => {
                    state.area = 'school';
                    state.floor = floor;
                    activeView = 'map';
                    render().then(() => openRoom(code));
                });
                rooms.append(button);
            });
            section.append(rooms);
            fragment.append(section);
        }
        const kitchen = document.createElement('section');
        kitchen.className = 'room-list-floor';
        const kitchenHeading = document.createElement('h3');
        kitchenHeading.textContent = 'Kitchen';
        const kitchenButton = document.createElement('button');
        kitchenButton.type = 'button';
        kitchenButton.className = 'room-list-item';
        kitchenButton.dataset.room = 'KITCHEN';
        kitchenButton.dataset.status = statuses.KITCHEN || fallbackStatus();
        kitchenButton.innerHTML = '<span class="room-list-cue" aria-hidden="true"></span><span class="room-list-name">Kitchen</span><span class="room-list-status"></span>';
        kitchenButton.querySelector('.room-list-status').textContent = LABELS[kitchenButton.dataset.status] || kitchenButton.dataset.status;
        kitchenButton.addEventListener('click', () => {
            state.area = 'kitchen';
            activeView = 'map';
            render().then(() => openRoom('KITCHEN'));
        });
        kitchen.append(kitchenHeading, kitchenButton);
        fragment.append(kitchen);
        roomList.replaceChildren(fragment);
    }

    async function showRoomList() {
        activeView = 'list';
        if (!roomList.dataset.loaded) {
            try {
                await buildRoomList();
                roomList.dataset.loaded = 'true';
            } catch {
                roomList.replaceChildren(createEmptyState('Room list unavailable', 'Reconnect and try again.'));
            }
        }
        render();
    }

    async function findRoom(event) {
        event.preventDefault();
        const query = roomSearchInput.value.trim().toLocaleLowerCase();
        if (!query) {
            roomSearchStatus.textContent = 'Enter a room number or name.';
            return;
        }
        if ('kitchen'.includes(query)) {
            state.area = 'kitchen';
            activeView = 'map';
            await render();
            openRoom('KITCHEN');
            roomSearchStatus.textContent = 'Kitchen opened.';
            return;
        }
        const parser = new DOMParser();
        for (const [floor, key] of Object.entries(floorMap)) {
            try {
                const svg = parser.parseFromString(await loadSvg(key), 'image/svg+xml');
                const group = [...svg.querySelectorAll('.fp-room[data-room]')].find(item =>
                    item.dataset.room.toLocaleLowerCase() === query
                    || (item.dataset.name || '').toLocaleLowerCase().includes(query)
                );
                if (!group) continue;
                state.area = 'school';
                state.floor = floor;
                activeView = 'map';
                await render();
                const target = [...plan.querySelectorAll('.fp-room')].find(item => item.dataset.room === group.dataset.room);
                target?.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'center' });
                openRoom(group.dataset.room);
                roomSearchStatus.textContent = `Room ${group.dataset.room} opened.`;
                return;
            } catch { /* Continue with the remaining floorplans. */ }
        }
        roomSearchStatus.textContent = 'No matching room was found.';
    }

    listToggle.addEventListener('click', showRoomList);
    mapToggle.addEventListener('click', () => { activeView = 'map'; render(); });
    roomSearch.addEventListener('submit', findRoom);

    const BADGE_STATES = {
        ok: ['success', 'OK', 'check-circle'],
        warn: ['pending', 'Attention', 'alert'],
        bad: ['failed', 'Urgent', 'x-circle'],
        stale: ['expired', 'Overdue', 'clock'],
    };

    function setStatusBadge(element, status) {
        const [className, label, icon] = BADGE_STATES[status] || ['expired', 'Unknown', 'clock'];
        const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('aria-hidden', 'true');
        const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
        use.setAttribute('href', `#i-${icon}`);
        svg.append(use);
        element.className = `badge ${className}`;
        element.replaceChildren(svg, document.createTextNode(label));
        element.setAttribute('aria-label', label);
    }

    async function loadStatuses() {
        try {
            const res = await fetch('/api/room-status');
            if (res.status === 401) { location.href = '/login'; return; }
            if (!res.ok) throw new Error();
            statuses = await res.json();
            statusFailed = false;
        } catch {
            const firstFailure = !statusFailed;
            statuses = {};
            statusFailed = true;
            if (firstFailure) window.HVRToast?.('Room statuses could not be refreshed. Try again when the connection is available.', 'warning');
        }
        applyStatuses();
    }

    window.loadStatuses = loadStatuses;

    const refreshStatus = document.getElementById('dashboard-refresh-status');
    let pullStartY = null;
    document.addEventListener('touchstart', event => {
        if (!window.matchMedia('(max-width: 900px)').matches
            || event.target.closest?.('dialog')
            || (document.scrollingElement?.scrollTop || 0) > 0) return;
        pullStartY = event.touches[0].clientY;
    }, { passive: true });
    document.addEventListener('touchend', async event => {
        if (pullStartY === null) return;
        const distance = event.changedTouches[0].clientY - pullStartY;
        pullStartY = null;
        if (distance < 70) return;
        if (refreshStatus) refreshStatus.hidden = false;
        try {
            await window.loadStatuses();
        } finally {
            window.setTimeout(() => { if (refreshStatus) refreshStatus.hidden = true; }, 350);
        }
    }, { passive: true });

    areaTabs.forEach((tab, index) => {
        tab.addEventListener('click', () => {
            state.area = tab.dataset.area;
            render();
        });
        tab.addEventListener('keydown', event => {
            let nextIndex;
            if (event.key === 'ArrowRight') nextIndex = (index + 1) % areaTabs.length;
            else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + areaTabs.length) % areaTabs.length;
            else if (event.key === 'Home') nextIndex = 0;
            else if (event.key === 'End') nextIndex = areaTabs.length - 1;
            else return;
            event.preventDefault();
            state.area = areaTabs[nextIndex].dataset.area;
            areaTabs[nextIndex].focus();
            render();
        });
    });
    floorSelect.addEventListener('change', () => {
        state.floor = floorSelect.value;
        render();
    });

    // ---- modal --------------------------------------------------------
    const LABELS = { ok: 'OK', warn: 'Attention', bad: 'Urgent', stale: 'Check overdue' };
    const RESULT = { PASS: 'Pass', FAIL: 'Fail', NA: 'N/A' };
    const TICKET = { OPEN: 'Open', IN_PROGRESS: 'In progress', DONE: 'Done' };

    function fillTable(el, head, rows, emptyTitle, emptyMessage, iconName) {
        el.replaceChildren();
        if (!rows.length) {
            el.append(createEmptyState(emptyTitle, emptyMessage, iconName, true));
            return;
        }
        const table = document.createElement('table');
        table.className = 'detail-table';
        table.classList.toggle('inventory-condition-table', el.id === 'tab-inventory');
        const thead = table.createTHead().insertRow();
        head.forEach(h => { const th = document.createElement('th'); th.scope = 'col'; th.textContent = h; thead.append(th); });
        const tbody = table.createTBody();
        rows.forEach(r => {
            const tr = tbody.insertRow();
            r.forEach(v => { tr.insertCell().textContent = v ?? '-'; });
        });
        el.append(table);
    }

    async function fetchRoom(room) {
        const url = dash.dataset.detailUrl.replace('__ROOM__', encodeURIComponent(room));
        const res = await fetch(url);
        if (res.status === 401) { location.href = '/login'; throw new Error('signed out'); }
        if (!res.ok) throw new Error('room not found');
        return res.json();
    }

    function setRoomLink(id, room) {
        const el = document.getElementById(id);
        if (el) el.href = el.dataset.url.replace('__ROOM__', encodeURIComponent(room));
    }

    let activeRoomRequest = 0;

    async function openRoom(room) {
        const requestId = ++activeRoomRequest;
        document.getElementById('modal-title').textContent = `Room ${room}`;
        const occupant = document.getElementById('modal-occupant');
        occupant.hidden = true;
        occupant.textContent = '';
        const badge = document.getElementById('modal-badge');
        const s = statuses[room] || fallbackStatus();
        setStatusBadge(badge, s);
        document.getElementById('modal-last').textContent = '...';
        document.getElementById('modal-insp').textContent = '...';
        document.getElementById('modal-last-by').textContent = '';
        document.getElementById('modal-insp-by').textContent = '';
        document.getElementById('modal-error').hidden = true;
        document.querySelectorAll('.detail-content').forEach(el => {
            el.innerHTML = '<span class="skeleton skeleton-line" aria-hidden="true"></span>';
        });
        ['act-check', 'act-inspect', 'act-report', 'act-edit-room'].forEach(id => setRoomLink(id, room));

        const qr = document.getElementById('modal-qr');
        if (qr) {
            qr.alt = `QR code for room ${room}`;
            qr.hidden = true;
            qr.dataset.room = room;
            document.getElementById('qr-loading').hidden = false;
            document.getElementById('qr-error').hidden = true;
            qr.src = dash.dataset.qrSvgUrl.replace('__ROOM__', encodeURIComponent(room));
            document.getElementById('qr-dl-png').href =
                dash.dataset.qrPngUrl.replace('__ROOM__', encodeURIComponent(room));
            document.getElementById('qr-label').href =
                dash.dataset.qrLabelUrl.replace('__ROOM__', encodeURIComponent(room));
        }
        if (!modal.open) {
            if (window.matchMedia('(min-width: 901px)').matches) modal.show();
            else modal.showModal();
        }

        try {
            const d = await fetchRoom(room);
            if (requestId !== activeRoomRequest) return;
            document.getElementById('modal-title').textContent = d.name || `Room ${room}`;
            if (d.occupant) {
                occupant.textContent = `Assigned people: ${d.occupant}`;
                occupant.hidden = false;
            }
            document.getElementById('modal-last').textContent = d.last_condition || 'Never';
            document.getElementById('modal-insp').textContent = d.last_inspection || 'Never';
            document.getElementById('modal-last-by').textContent = d.last_condition_by ? `by ${d.last_condition_by}` : '';
            document.getElementById('modal-insp-by').textContent = d.last_inspection_by ? `by ${d.last_inspection_by}` : '';
            fillTable(document.getElementById('tab-inspection'), ['Item', 'Result', 'Note'],
                d.inspection.map(i => [i.item, RESULT[i.result] || i.result, i.note]),
                'No inspection results', 'This room has no inspection results recorded yet.', 'i-clipboard-check');
            const combinedItems = [
                ...d.condition.map(item => ({
                    name: item.item, type: 'Condition', details: item.state,
                    expected: '-', actual: '-', note: '-',
                })),
                ...d.inventory.map(item => ({
                    name: item.item, type: 'Inventory', details: item.description,
                    expected: item.expected, actual: item.actual, note: item.note,
                })),
            ];
            fillTable(document.getElementById('tab-inventory'),
                ['Item', 'Type / condition', 'Expected', 'Counted', 'Comment'],
                combinedItems.map(item => [
                    item.name, item.type === 'Condition'
                        ? `${item.type}: ${item.details}`
                        : [item.type, item.details].filter(Boolean).join(' — '),
                    item.expected, item.actual, item.note,
                ]), 'No inventory or condition results',
                'No inventory or condition results have been recorded for this room.', 'i-box');
            const ticketsPanel = document.getElementById('tab-tickets');
            ticketsPanel.closest('.detail-section').hidden = !Array.isArray(d.tickets);
            fillTable(ticketsPanel, ['Issue', 'Status'],
                (d.tickets || []).map(t => [t.title, TICKET[t.status] || t.status]),
                'No maintenance requests', 'No issues have been reported for this room.', 'i-wrench');
        } catch {
            if (requestId !== activeRoomRequest) return;
            document.getElementById('modal-last').textContent = '-';
            document.getElementById('modal-insp').textContent = '-';
            document.getElementById('modal-error').textContent = 'Room details could not be loaded. Please try again.';
            document.getElementById('modal-error').hidden = false;
            window.HVRToast?.('Room details could not be loaded. Please try again.', 'error');
        }
    }

    const qr = document.getElementById('modal-qr');
    qr?.addEventListener('load', () => {
        qr.hidden = false;
        document.getElementById('qr-loading').hidden = true;
        document.getElementById('qr-error').hidden = true;
    });
    qr?.addEventListener('error', () => {
        qr.hidden = true;
        document.getElementById('qr-loading').hidden = true;
        document.getElementById('qr-error').hidden = false;
        window.HVRToast?.('The room QR code could not be loaded. Try again or use the room number.', 'error');
    });

    document.getElementById('modal-close').addEventListener('click', () => modal.close());
    // click on the backdrop closes the modal
    modal.addEventListener('click', e => { if (e.target === modal) modal.close(); });

    window.addEventListener('hashchange', () => { readHash(); render(); });

    // ---- start-up: honours /dashboard?room=101 (QR codes, links after saving a form)
    async function init() {
        readHash();
        const wanted = new URLSearchParams(location.search).get('room');
        if (wanted) {
            try {
                const d = await fetchRoom(wanted);
                const floor = `${d.section}|${d.level}`;
                if (wanted.toUpperCase() === 'KITCHEN') {
                    state.area = 'kitchen';
                } else if (floorMap[floor]) {
                    state.area = 'school';
                    state.floor = floor;
                }
            } catch { /* unknown room: just show the dashboard */ }
        }
        await loadStatuses();
        await render();
        if (wanted) openRoom(wanted);
    }
    function startStatusPolling() {
        clearInterval(statusTimer);
        if (!document.hidden) statusTimer = setInterval(loadStatuses, 60000);
    }
    document.addEventListener('visibilitychange', () => {
        if (document.hidden) clearInterval(statusTimer);
        else {
            loadStatuses();
            startStatusPolling();
        }
    });
    init().then(startStatusPolling);
})();
