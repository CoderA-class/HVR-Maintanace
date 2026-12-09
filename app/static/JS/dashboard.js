(() => {
    const dash = document.querySelector('.dash');
    const plan = document.getElementById('plan');
    const modal = document.getElementById('room-modal');
    const warning = document.getElementById('status-warning');
    const svgBase = dash.dataset.svgBase;
    const editRoomUrl = dash.dataset.editRoomUrl || '';

    const floorMap = JSON.parse(dash.dataset.floors);   // "section|level" -> svg key
    const state = {
        section: document.querySelector('[data-section]').dataset.section,
        level: document.querySelector('[data-level]').dataset.level,
    };
    let statuses = {};
    let statusFailed = false;
    const svgCache = {};
    let hoverTimer;

    // ---- in-app room QR scanner --------------------------------------
    const scannerModal = document.getElementById('qr-scanner-modal');
    const scannerVideo = document.getElementById('qr-scanner-video');
    const scannerStatus = document.getElementById('qr-scanner-status');
    const startCameraButton = document.getElementById('qr-camera-start');
    const stopCameraButton = document.getElementById('qr-camera-stop');
    let cameraStream = null;
    let scanning = false;
    let scanBusy = false;

    function roomCodeFromQr(rawValue) {
        const value = String(rawValue || '').trim();
        const validCode = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,29}$/;
        if (validCode.test(value)) return value;
        try {
            const parsed = new URL(value, window.location.origin);
            const match = parsed.pathname.match(/^\/room\/([^/]+)\/?$/);
            if (!match) return null;
            const code = decodeURIComponent(match[1]);
            return validCode.test(code) ? code : null;
        } catch {
            return null;
        }
    }

    function openScannedRoom(rawValue) {
        const code = roomCodeFromQr(rawValue);
        if (!code) {
            scannerStatus.textContent = 'That QR code is not a valid room link. Try another code or enter the room code below.';
            return false;
        }
        stopQrCamera();
        window.location.assign(`/room/${encodeURIComponent(code)}`);
        return true;
    }

    function stopQrCamera() {
        scanning = false;
        scanBusy = false;
        if (cameraStream) {
            cameraStream.getTracks().forEach(track => track.stop());
            cameraStream = null;
        }
        if (scannerVideo) {
            scannerVideo.pause();
            scannerVideo.srcObject = null;
            scannerVideo.hidden = true;
        }
        if (startCameraButton) startCameraButton.hidden = false;
        if (stopCameraButton) stopCameraButton.hidden = true;
    }

    async function scanVideoFrame(detector) {
        if (!scanning || !scannerVideo) return;
        if (scannerVideo.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA && !scanBusy) {
            scanBusy = true;
            try {
                const results = await detector.detect(scannerVideo);
                if (results.length) {
                    openScannedRoom(results[0].rawValue);
                    return;
                }
            } catch {
                scannerStatus.textContent = 'Could not read the QR code. Hold it steady in the camera view.';
            } finally {
                scanBusy = false;
            }
        }
        if (scanning) requestAnimationFrame(() => scanVideoFrame(detector));
    }

    startCameraButton?.addEventListener('click', async () => {
        if (!('BarcodeDetector' in window)) {
            scannerStatus.textContent = 'Live scanning is not supported by this browser. Take a QR photo below or enter the room code.';
            return;
        }
        if (!window.isSecureContext && !['localhost', '127.0.0.1'].includes(location.hostname)) {
            scannerStatus.textContent = 'Live camera access requires HTTPS. Take a QR photo below or enter the room code instead.';
            return;
        }
        if (!navigator.mediaDevices?.getUserMedia) {
            scannerStatus.textContent = 'Camera access is unavailable in this browser. Take a QR photo below or enter the room code.';
            return;
        }
        try {
            const detector = new BarcodeDetector({ formats: ['qr_code'] });
            cameraStream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: 'environment' } },
                audio: false,
            });
            scannerVideo.srcObject = cameraStream;
            scannerVideo.hidden = false;
            await scannerVideo.play();
            scanning = true;
            startCameraButton.hidden = true;
            stopCameraButton.hidden = false;
            scannerStatus.textContent = 'Point the camera at the room QR code.';
            requestAnimationFrame(() => scanVideoFrame(detector));
        } catch (error) {
            stopQrCamera();
            if (error.name === 'NotAllowedError' || error.name === 'PermissionDeniedError') {
                scannerStatus.textContent = 'Camera permission was denied. Allow it in browser settings, take a QR photo below, or enter the room code.';
            } else {
                scannerStatus.textContent = 'Could not start the camera. Take a QR photo below or enter the room code instead.';
            }
        }
    });

    stopCameraButton?.addEventListener('click', () => {
        stopQrCamera();
        scannerStatus.textContent = 'Camera stopped. You can enter the room code below.';
    });
    document.getElementById('open-qr-scanner')?.addEventListener('click', () => {
        scannerStatus.textContent = 'Scan with the camera, take a QR photo, or enter the room code.';
        scannerModal.showModal();
    });
    document.getElementById('qr-scanner-close')?.addEventListener('click', () => scannerModal.close());
    scannerModal?.addEventListener('close', stopQrCamera);
    scannerModal?.addEventListener('click', event => {
        if (event.target === scannerModal) scannerModal.close();
    });
    document.getElementById('qr-room-form')?.addEventListener('submit', event => {
        event.preventDefault();
        const field = document.getElementById('qr-room-code');
        if (!roomCodeFromQr(field.value)) {
            scannerStatus.textContent = 'Enter a valid room code, such as 48 or KITCHEN.';
            field.focus();
            return;
        }
        openScannedRoom(field.value);
    });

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
        const buttonSize = 42;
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

    const floorKey = () => floorMap[`${state.section}|${state.level}`];

    // ---- floor toggle -------------------------------------------------
    function syncButtons() {
        const validLevels = [...document.querySelectorAll('[data-level]')].filter(button =>
            floorMap[`${state.section}|${button.dataset.level}`]
        );
        document.querySelectorAll('[data-level]').forEach(button => {
            const available = validLevels.includes(button);
            button.hidden = !available;
            button.disabled = !available;
        });
        document.querySelectorAll('[data-section]').forEach(b =>
            b.setAttribute('aria-pressed', b.dataset.section === state.section));
        document.querySelectorAll('[data-level]').forEach(b =>
            b.setAttribute('aria-pressed', b.dataset.level === state.level));
    }

    function readHash() {
        const hit = Object.entries(floorMap).find(([, key]) => key === location.hash.slice(1));
        if (hit) [state.section, state.level] = hit[0].split('|');
    }

    async function loadSvg(key) {
        if (!svgCache[key]) {
            const res = await fetch(`${svgBase}${key}.svg?v=${Date.now()}`);
            if (!res.ok) throw new Error('Floorplan not found: ' + key);
            svgCache[key] = await res.text();
        }
        return svgCache[key];
    }

    async function render() {
        syncButtons();
        const key = floorKey();
        if (!key) { plan.textContent = 'No floorplan configured for this floor.'; return; }
        history.replaceState(null, '', location.pathname + '#' + key);   // also drops ?room=
        try {
            plan.innerHTML = await loadSvg(key);
        } catch (e) {
            plan.textContent = 'Could not load the floorplan.';
            return;
        }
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
    }

    async function loadStatuses() {
        try {
            const res = await fetch('/api/room-status');
            if (res.status === 401) { location.href = '/login'; return; }
            if (!res.ok) throw new Error();
            statuses = await res.json();
            statusFailed = false;
        } catch {
            statuses = {};
            statusFailed = true;
        }
        applyStatuses();
    }

    document.querySelectorAll('[data-section]').forEach(b =>
        b.addEventListener('click', () => {
            state.section = b.dataset.section;
            if (!floorMap[`${state.section}|${state.level}`]) {
                const firstLevel = [...document.querySelectorAll('[data-level]')].find(level =>
                    floorMap[`${state.section}|${level.dataset.level}`]
                );
                if (firstLevel) state.level = firstLevel.dataset.level;
            }
            render();
        }));
    document.querySelectorAll('[data-level]').forEach(b =>
        b.addEventListener('click', () => { state.level = b.dataset.level; render(); }));

    // ---- modal --------------------------------------------------------
    const LABELS = { ok: 'OK', warn: 'Attention', bad: 'Urgent', stale: 'Check overdue' };
    const RESULT = { PASS: 'Pass', FAIL: 'Fail', NA: 'N/A' };
    const TICKET = { OPEN: 'Open', IN_PROGRESS: 'In progress', DONE: 'Done' };

    function fillTable(el, head, rows) {
        el.replaceChildren();
        if (!rows.length) {
            const p = document.createElement('p');
            p.className = 'muted';
            p.textContent = 'Nothing recorded yet.';
            el.append(p);
            return;
        }
        const table = document.createElement('table');
        table.className = 'detail-table';
        const thead = table.createTHead().insertRow();
        head.forEach(h => { const th = document.createElement('th'); th.textContent = h; thead.append(th); });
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
        badge.className = 'badge ' + s;
        badge.textContent = LABELS[s] || 'Unknown';
        document.getElementById('modal-last').textContent = '...';
        document.getElementById('modal-insp').textContent = '...';
        document.getElementById('modal-last-by').textContent = '';
        document.getElementById('modal-insp-by').textContent = '';
        document.getElementById('modal-error').hidden = true;
        document.querySelectorAll('.detail-content').forEach(el => {
            el.textContent = 'Loading...';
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
            document.getElementById('qr-dl-svg').href =
                dash.dataset.qrSvgUrl.replace('__ROOM__', encodeURIComponent(room)) + '?download=1';
            document.getElementById('qr-label').href =
                dash.dataset.qrLabelUrl.replace('__ROOM__', encodeURIComponent(room));
        }
        if (!modal.open) modal.showModal();

        try {
            const d = await fetchRoom(room);
            if (requestId !== activeRoomRequest) return;
            document.getElementById('modal-title').textContent = d.name || `Room ${room}`;
            if (d.occupant) {
                occupant.textContent = `Assigned occupant: ${d.occupant}`;
                occupant.hidden = false;
            }
            document.getElementById('modal-last').textContent = d.last_condition || 'Never';
            document.getElementById('modal-insp').textContent = d.last_inspection || 'Never';
            document.getElementById('modal-last-by').textContent = d.last_condition_by ? `by ${d.last_condition_by}` : '';
            document.getElementById('modal-insp-by').textContent = d.last_inspection_by ? `by ${d.last_inspection_by}` : '';
            fillTable(document.getElementById('tab-inspection'), ['Item', 'Result', 'Note'],
                d.inspection.map(i => [i.item, RESULT[i.result] || i.result, i.note]));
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
                ]));
            fillTable(document.getElementById('tab-tickets'), ['Issue', 'Status'],
                d.tickets.map(t => [t.title, TICKET[t.status] || t.status]));
        } catch {
            if (requestId !== activeRoomRequest) return;
            document.getElementById('modal-last').textContent = '-';
            document.getElementById('modal-insp').textContent = '-';
            document.getElementById('modal-error').textContent = 'Room details could not be loaded. Please try again.';
            document.getElementById('modal-error').hidden = false;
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
    });

    document.getElementById('modal-close').addEventListener('click', () => modal.close());
    // click on the backdrop closes the modal
    modal.addEventListener('click', e => { if (e.target === modal) modal.close(); });

    // ---- browser full screen -----------------------------------------
    document.getElementById('fs-btn').addEventListener('click', () => {
        if (document.fullscreenElement) document.exitFullscreen();
        else document.documentElement.requestFullscreen?.();
    });

    window.addEventListener('hashchange', () => { readHash(); render(); });

    // ---- start-up: honours /dashboard?room=101 (QR codes, links after saving a form)
    async function init() {
        readHash();
        const wanted = new URLSearchParams(location.search).get('room');
        if (wanted) {
            try {
                const d = await fetchRoom(wanted);
                state.section = d.section;
                state.level = d.level;
            } catch { /* unknown room: just show the dashboard */ }
        }
        await loadStatuses();
        await render();
        if (wanted) openRoom(wanted);
    }
    init();
    setInterval(loadStatuses, 60000);   // keep wall displays fresh
})();
