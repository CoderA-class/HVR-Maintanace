(() => {

    document.querySelectorAll('.recent-report-card, .managed-room-card, .dashboard-stat, .progress-card, .card')
        .forEach((card, index) => card.style.setProperty('--i', String(Math.min(index, 8))));

    document.querySelectorAll('input[type="text"], input[type="search"], input[type="number"], input[type="email"], input[type="tel"], input[type="password"], textarea').forEach(input => {
        if (!input.hasAttribute('enterkeyhint')) input.enterKeyHint = input.type === 'search' ? 'search' : 'next';
        if (!input.hasAttribute('inputmode')) {
            input.inputMode = input.type === 'number' ? 'decimal'
                : input.type === 'search' ? 'search'
                    : input.type === 'email' ? 'email'
                        : input.type === 'tel' ? 'tel' : 'text';
        }
    });

    // 2. Pages bottom sheet (phones).
    const sheet = document.getElementById('pages-sheet');
    document.getElementById('pages-open')?.addEventListener('click', () => sheet?.showModal());
    document.getElementById('pages-close')?.addEventListener('click', () => sheet?.close());
    sheet?.addEventListener('click', event => { if (event.target === sheet) sheet.close(); });

    // 3. Room check action sheet (phones).
    const actionSheet = document.getElementById('mobile-action-sheet');
    const actionOptions = document.getElementById('mobile-action-options');
    const scanPanel = document.getElementById('mobile-scan-panel');
    const roomPanel = document.getElementById('mobile-room-panel');
    const video = document.getElementById('mobile-qr-video');
    const scanStatus = document.getElementById('mobile-qr-status');
    const qrPhoto = document.getElementById('mobile-qr-photo');
    const decodePhotoButton = document.getElementById('mobile-qr-photo-decode');
    let cameraStream;
    let scanTimer;

    const showStatus = message => {
        if (!scanStatus) return;
        if (scanStatus.dataset.notifiedMessage !== message) {
            window.HVRToast?.(message, 'warning');
            scanStatus.dataset.notifiedMessage = message;
        }
        scanStatus.textContent = message;
        scanStatus.hidden = false;
    };

    function stopScanner() {
        clearTimeout(scanTimer);
        cameraStream?.getTracks().forEach(track => track.stop());
        cameraStream = null;
        if (video) {
            video.srcObject = null;
            video.hidden = true;
        }
    }

    function showActionOptions() {
        stopScanner();
        if (actionOptions) actionOptions.hidden = false;
        if (scanPanel) scanPanel.hidden = true;
        if (roomPanel) roomPanel.hidden = true;
        if (scanStatus) scanStatus.hidden = true;
    }

    function roomCodeFromQr(value) {
        const validCode = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,29}$/;
        const raw = value.trim();
        if (validCode.test(raw)) return raw;
        try {
            const path = new URL(raw, window.location.origin).pathname;
            const match = path.match(/^\/room\/([^/]+)\/?$/);
            const code = match ? decodeURIComponent(match[1]) : '';
            return validCode.test(code) ? code : null;
        } catch {
            return null;
        }
    }

    function openRoomCode(code) {
        const target = actionSheet.dataset.roomStartUrl.replace('__ROOM__', encodeURIComponent(code));
        stopScanner();
        window.location.assign(target);
    }

    async function scanFrame(detector) {
        if (!cameraStream || !video) return;
        if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
            try {
                const codes = await detector.detect(video);
                const code = codes.length ? roomCodeFromQr(codes[0].rawValue) : null;
                if (code) {
                    openRoomCode(code);
                    return;
                }
            } catch {
                showStatus('Could not read the QR code. Try again or enter the room number.');
            }
        }
        scanTimer = setTimeout(() => scanFrame(detector), 180);
    }

    async function startScanner() {
        if (!('BarcodeDetector' in window)) {
            showStatus('QR scanning is not available in this browser. Enter the room number instead.');
            return;
        }
        if (!navigator.mediaDevices?.getUserMedia) {
            showStatus('Camera unavailable. Choose a QR photo or enter the room number.');
            return;
        }
        try {
            const detector = new BarcodeDetector({ formats: ['qr_code'] });
            cameraStream = await navigator.mediaDevices.getUserMedia({
                video: { facingMode: { ideal: 'environment' } },
                audio: false,
            });
            video.srcObject = cameraStream;
            video.hidden = false;
            await video.play();
            scanFrame(detector);
        } catch {
            stopScanner();
            showStatus('Camera unavailable. Choose a QR photo or enter the room number.');
        }
    }

    document.getElementById('mobile-action-open')?.addEventListener('click', () => {
        showActionOptions();
        actionSheet?.showModal();
    });
    document.getElementById('mobile-action-close')?.addEventListener('click', () => actionSheet?.close());
    document.getElementById('mobile-scan-open')?.addEventListener('click', () => {
        if (actionOptions) actionOptions.hidden = true;
        if (scanPanel) scanPanel.hidden = false;
        startScanner();
    });
    decodePhotoButton?.addEventListener('click', async () => {
        const file = qrPhoto?.files?.[0];
        if (!file) {
            showStatus('Choose a QR photo first, or enter the room number.');
            return;
        }
        if (!('BarcodeDetector' in window) || typeof createImageBitmap !== 'function') {
            showStatus('Photo scanning is not supported in this browser. Enter the room number instead.');
            return;
        }
        try {
            const bitmap = await createImageBitmap(file);
            const detector = new BarcodeDetector({ formats: ['qr_code'] });
            const codes = await detector.detect(bitmap);
            bitmap.close?.();
            const code = codes.length ? roomCodeFromQr(codes[0].rawValue) : null;
            if (code) openRoomCode(code);
            else showStatus('No room QR code was found in that photo. Try another image or enter the room number.');
        } catch {
            showStatus('The QR photo could not be read. Try another photo or enter the room number.');
        }
    });
    document.getElementById('mobile-room-open')?.addEventListener('click', () => {
        if (actionOptions) actionOptions.hidden = true;
        if (roomPanel) roomPanel.hidden = false;
        roomPanel?.querySelector('input')?.focus();
    });
    actionSheet?.querySelectorAll('[data-action-back]').forEach(button => {
        button.addEventListener('click', showActionOptions);
    });
    actionSheet?.addEventListener('close', stopScanner);
    actionSheet?.addEventListener('click', event => {
        if (event.target === actionSheet) actionSheet.close();
    });

    document.querySelectorAll('dialog.sheet, dialog.modal').forEach(dialog => {
        let startY = null;
        dialog.addEventListener('touchstart', event => {
            if (dialog.scrollTop === 0) startY = event.touches[0].clientY;
        }, { passive: true });
        dialog.addEventListener('touchmove', event => {
            if (startY === null) return;
            const distance = event.touches[0].clientY - startY;
            if (distance > 0) dialog.style.transform = `translateY(${distance}px)`;
        }, { passive: true });
        const finishSwipe = event => {
            if (startY === null) return;
            const distance = event.changedTouches[0].clientY - startY;
            dialog.style.transform = '';
            startY = null;
            if (distance > 110 && dialog.open) dialog.close();
        };
        dialog.addEventListener('touchend', finishSwipe, { passive: true });
        dialog.addEventListener('touchcancel', () => {
            startY = null;
            dialog.style.transform = '';
        }, { passive: true });
    });

    document.addEventListener('click', event => {
        if (!(event.target instanceof Element) || !event.target.closest('.mbar-item, .btn.primary, .choice')) return;
        navigator.vibrate?.(8);
    });

    // 4. Hide the tab bar while the on-screen keyboard is up so it never covers a field.
    const typing = el => el && /^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName)
        && !['checkbox', 'radio', 'button', 'submit', 'range'].includes(el.type);
    document.addEventListener('focusin', e => { if (typing(e.target)) document.body.classList.add('kb-open'); });
    document.addEventListener('focusout', () => {
        setTimeout(() => { if (!typing(document.activeElement)) document.body.classList.remove('kb-open'); }, 50);
    });

    // 5. Standalone (installed) mode flag for CSS tweaks.
    if (window.matchMedia('(display-mode: standalone)').matches || navigator.standalone) {
        document.body.classList.add('is-standalone');
    }
})();
