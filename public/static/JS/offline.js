(() => {
    const storage = window.HVROfflineStore;
    const shell = document.querySelector('.shell-main');
    const userId = shell?.dataset.currentUserId || '';
    const statusNotice = document.getElementById('offline-sync-status');
    const sessionNotice = document.getElementById('check-session-notices');
    const sessionList = document.getElementById('check-session-list');
    const sessionToggle = document.getElementById('check-session-toggle');
    const form = document.querySelector('form[data-offline-form]');
    const recordStatus = form?.querySelector('[data-record-sync-status]');
    const idPattern = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
    const excludedDraftFields = new Set([
        '_csrf', 'offline_user_id', 'offline_draft_id', 'offline_submission_id',
        'check_images', 'check_images_camera',
    ]);
    let activeDraftId = null;
    let savingTimer = null;
    let draftSaveQueue = Promise.resolve();
    let sessionsExpanded = false;
    let syncing = false;
    let registration = null;
    let restoring = false;
    let submissionPending = false;
    let submissionCompleted = false;
    let stopping = false;
    let syncFailureNotified = false;
    const fileRestorePending = new Set();

    function newId() {
        if (window.crypto?.randomUUID) return window.crypto.randomUUID();
        const bytes = new Uint8Array(16);
        window.crypto.getRandomValues(bytes);
        bytes[6] = (bytes[6] & 0x0f) | 0x40;
        bytes[8] = (bytes[8] & 0x3f) | 0x80;
        const value = [...bytes].map(byte => byte.toString(16).padStart(2, '0')).join('');
        return `${value.slice(0, 8)}-${value.slice(8, 12)}-${value.slice(12, 16)}-${value.slice(16, 20)}-${value.slice(20)}`;
    }

    function setNotice(message) {
        if (!statusNotice) return;
        statusNotice.textContent = message;
        statusNotice.hidden = !message;
    }

    function setRecordStatus(state, message) {
        if (!recordStatus) return;
        recordStatus.dataset.state = state;
        recordStatus.textContent = message;
    }

    function notifyToast(message, kind = 'info') {
        window.HVRToast?.(message, kind);
    }

    function showStorageError(error) {
        console.error('Offline data could not be saved.', error);
        setNotice('Offline saving is unavailable. Keep this page open and reconnect before leaving.');
        notifyToast('Offline data could not be saved. Keep this page open and reconnect before leaving.', 'error');
    }

    function showSubmissionError(message) {
        if (!form) return;
        let error = form.parentElement.querySelector('[data-submit-error]');
        if (!error) {
            error = document.createElement('p');
            error.className = 'form-error';
            error.setAttribute('role', 'alert');
            error.dataset.submitError = 'true';
            form.before(error);
        }
        error.textContent = message;
        error.scrollIntoView({ behavior: 'smooth', block: 'center' });
        error.focus({ preventScroll: true });
    }

    async function rejectedSubmissionMessage(response) {
        try {
            const html = await response.text();
            const documentFromResponse = new DOMParser().parseFromString(html, 'text/html');
            const message = documentFromResponse.querySelector('.form-error[role="alert"]')
                ?.textContent.trim();
            if (message) return message;
        } catch (error) {
            console.warn('The server rejection message could not be read.', error);
        }
        return `The server could not accept this check (${response.status}). Your answers are still on this page.`;
    }

    function serializeForm(target) {
        return [...new FormData(target).entries()].map(([name, value]) => ({
            name,
            value,
            filename: value instanceof File ? value.name : null,
        }));
    }

    function formDataFromEntries(entries) {
        const data = new FormData();
        const imageNames = new Set(['check_images', 'check_images_camera']);
        entries.forEach(entry => {
            if (imageNames.has(entry.name) && entry.value instanceof Blob && entry.value.size === 0) {
                return;
            }
            if (entry.value instanceof Blob) {
                data.append(entry.name, entry.value, entry.filename || 'upload');
            } else {
                data.append(entry.name, String(entry.value));
            }
        });
        return data;
    }

    function uploadCheckPhoto(uploadUrl, apiKey, blob, upsert, onProgress) {
        return new Promise((resolve, reject) => {
            const xhr = new XMLHttpRequest();
            xhr.open('PUT', uploadUrl);
            xhr.withCredentials = false;
            xhr.setRequestHeader('apikey', apiKey);
            xhr.setRequestHeader('Authorization', `Bearer ${apiKey}`);
            xhr.setRequestHeader('Content-Type', blob.type || 'application/octet-stream');
            xhr.setRequestHeader('x-upsert', upsert ? 'true' : 'false');
            xhr.upload.addEventListener('progress', event => {
                if (event.lengthComputable) onProgress(Math.round((event.loaded / event.total) * 100));
            });
            xhr.addEventListener('load', () => {
                if (xhr.status >= 200 && xhr.status < 300) resolve();
                else reject(new Error('A photo could not be uploaded. Check your connection and try again.'));
            });
            xhr.addEventListener('error', () => reject(new Error('A photo could not be uploaded. Check your connection and try again.')));
            xhr.addEventListener('abort', () => reject(new Error('A photo upload was cancelled.')));
            xhr.send(blob);
        });
    }

    function setPhotoUploadState(index, state, message, progress) {
        const card = form?.querySelector(`.check-image-preview[data-upload-index="${index}"]`);
        if (!card) return;
        const bar = card.querySelector('.check-image-upload-progress');
        const label = card.querySelector('.check-image-upload-status');
        const retry = card.querySelector('.check-image-retry');
        if (bar) {
            bar.hidden = false;
            if (progress !== undefined) bar.value = progress;
            bar.dataset.state = state;
        }
        if (label) label.textContent = message;
        if (retry) retry.hidden = state !== 'failed';
    }

    async function prepareCheckImageEntries(entries, submissionId) {
        const imageNames = new Set(['check_images', 'check_images_camera']);
        const images = entries.filter(entry => imageNames.has(entry.name)
            && entry.value instanceof Blob && entry.value.size > 0);
        if (!images.length) return null;

        const csrf = entries.find(entry => entry.name === '_csrf')?.value || '';
        const paths = [];
        for (const [imageIndex, image] of images.entries()) {
            const response = await fetch('/checks/images/upload-url', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': String(csrf) },
                body: JSON.stringify({ submission_id: submissionId, image_index: imageIndex }),
                credentials: 'same-origin',
                cache: 'no-store',
            });
            let result;
            try {
                result = await response.json();
            } catch {
                throw new Error('Photo storage could not prepare the upload. Try again shortly.');
            }
            if (!response.ok) throw new Error(result.error || 'Photo storage could not prepare the upload.');
            if (!result.enabled) return null;

            setPhotoUploadState(imageIndex, 'uploading', 'Uploading · 0%', 0);
            try {
                await uploadCheckPhoto(
                    result.upload_url,
                    result.api_key,
                    image.value,
                    result.upsert,
                    percent => {
                    setPhotoUploadState(imageIndex, 'uploading', `Uploading · ${percent}%`, percent);
                    },
                );
            } catch (error) {
                setPhotoUploadState(imageIndex, 'failed', 'Upload failed. Retry the submission.', 0);
                throw error;
            }
            setPhotoUploadState(imageIndex, 'complete', 'Upload complete', 100);
            paths.push(result.storage_path);
        }
        return paths;
    }

    async function submissionEntries(entries, submissionId) {
        const paths = await prepareCheckImageEntries(entries, submissionId);
        if (paths === null) return entries;
        const imageNames = new Set(['check_images', 'check_images_camera']);
        const result = entries.filter(entry => !imageNames.has(entry.name));
        if (paths.length) result.push({ name: 'check_image_paths', value: JSON.stringify(paths) });
        return result;
    }

    function refreshOutboxSecurityFields(item) {
        const csrf = document.querySelector('input[name="_csrf"]')?.value;
        const fields = item.fields.map(entry => entry.name === '_csrf' && csrf
            ? { ...entry, value: csrf }
            : entry.name === 'offline_user_id'
                ? { ...entry, value: userId }
                : entry);
        if (csrf && !fields.some(entry => entry.name === '_csrf')) {
            fields.push({ name: '_csrf', value: csrf, filename: null });
        }
        item.fields = fields;
    }

    function meaningful(entries) {
        return Array.isArray(entries) && entries.some(entry => {
            if (!entry || typeof entry.name !== 'string') return false;
            if (excludedDraftFields.has(entry.name) || entry.name === 'type') return false;
            if (entry.value instanceof Blob) return entry.value.size > 0;
            return String(entry.value).trim() !== '';
        });
    }

    async function refreshDashboard() {
        if (!storage || !userId) return;
        const [allDrafts, allOutbox] = await Promise.all([
            storage.all('drafts'),
            storage.all('outbox'),
        ]);
        const userOutbox = allOutbox.filter(item => String(item.userId) === String(userId));
        const outboxById = new Map(userOutbox.map(item => [item.id, item]));
        const outboxIds = new Set(userOutbox.map(item => item.id));
        const now = Date.now();
        const userDrafts = allDrafts.filter(draft =>
            String(draft.userId) === String(userId)
                && draft.kind === 'check'
        );
        const discardedDrafts = allDrafts.filter(draft =>
            String(draft.userId) === String(userId)
                && !outboxIds.has(draft.id)
                && (now - draft.updatedAt > 30 * 24 * 60 * 60 * 1000
                    || (draft.kind === 'check' && !meaningful(draft.fields)))
        );
        await Promise.all(discardedDrafts.map(draft => storage.remove('drafts', draft.id)));
        const discardedIds = new Set(discardedDrafts.map(draft => draft.id));
        const drafts = userDrafts
            .filter(draft => !discardedIds.has(draft.id))
            .sort((left, right) => right.updatedAt - left.updatedAt);

        if (sessionNotice && sessionList) {
            sessionList.replaceChildren();
            if (drafts.length <= 1) sessionsExpanded = false;
            drafts.forEach((draft, index) => {
                const pending = outboxById.get(draft.id);
                const row = document.createElement('article');
                row.className = 'check-session-item';
                row.hidden = !sessionsExpanded && index > 0;
                const detail = document.createElement('div');
                const title = document.createElement('strong');
                title.textContent = `${draft.label} · Room ${draft.room}`;
                const state = document.createElement('p');
                state.className = 'muted';
                state.textContent = pending
                    ? pending.state === 'needs-review'
                        ? 'Needs review before it can sync.'
                        : pending.state === 'needs-login'
                            ? 'Waiting for you to sign in again.'
                            : 'Saved on this device; waiting to sync.'
                    : `In progress · saved ${new Date(draft.updatedAt).toLocaleString('en-ZA', { timeZone: 'Africa/Johannesburg' })}`;
                detail.append(title, state);

                const resume = document.createElement('a');
                resume.className = 'btn small draft-resume';
                resume.href = makeResumeUrl(draft);
                resume.setAttribute('aria-label', `Resume ${draft.label} for room ${draft.room}`);
                resume.innerHTML = '<svg aria-hidden="true"><use href="#i-arrow"></use></svg><span>Resume</span>';
                row.append(detail, resume);
                sessionList.append(row);
            });
            sessionNotice.hidden = drafts.length === 0;
            if (sessionToggle) {
                sessionToggle.hidden = drafts.length <= 1;
                sessionToggle.setAttribute('aria-expanded', String(sessionsExpanded));
                sessionToggle.textContent = sessionsExpanded
                    ? sessionToggle.dataset.showLess
                    : `${sessionToggle.dataset.showMore} (${drafts.length - 1})`;
            }
        }

        if (recordStatus && activeDraftId) {
            const current = outboxById.get(activeDraftId);
            if (current?.state === 'needs-review') setRecordStatus('review', 'Needs review');
            else if (current?.state === 'needs-login') setRecordStatus('review', 'Sign in to sync');
            else if (current) setRecordStatus(syncing ? 'syncing' : 'queued', syncing ? 'Syncing' : 'Queued to sync');
            else if (await storage.get('drafts', activeDraftId)) setRecordStatus('saved', 'Saved on this device');
            else setRecordStatus('draft', 'Not saved yet');
        }
        if (!navigator.onLine) {
            const count = userOutbox.length;
            setNotice(count
                ? `Offline · ${count} saved record${count === 1 ? '' : 's'} will sync when you're connected.`
                : 'Offline · changes to an open form are saved on this device.');
        } else if (syncing) {
            setNotice('Syncing saved records…');
        } else if (userOutbox.some(item => item.state === 'needs-review')) {
            setNotice('A saved record needs review. Open its in-progress session on the dashboard.');
        } else if (userOutbox.length) {
            setNotice(`${userOutbox.length} saved record${userOutbox.length === 1 ? '' : 's'} waiting to sync.`);
        } else {
            setNotice('');
        }
    }

    function makeResumeUrl(draft) {
        const url = new URL(draft.url, location.origin);
        if (url.origin !== location.origin) return location.pathname;
        url.searchParams.set('resume', draft.id);
        return `${url.pathname}${url.search}${url.hash}`;
    }

    async function clearCompleted(id) {
        if (!storage || !idPattern.test(id)) return;
        const [draft, queued] = await Promise.all([
            storage.get('drafts', id),
            storage.get('outbox', id),
        ]);
        if (draft && String(draft.userId) === String(userId)) await storage.remove('drafts', id);
        if (queued && String(queued.userId) === String(userId)) await storage.remove('outbox', id);
    }

    async function completeSubmission(id) {
        if (activeDraftId === id) {
            submissionCompleted = true;
            clearTimeout(savingTimer);
            await saveDraft();
        }
        await clearCompleted(id);
    }

    async function saveDraftNow() {
        if (!form || !storage || !activeDraftId || restoring || stopping || submissionCompleted) return;
        let entries = serializeForm(form).filter(entry => !excludedDraftFields.has(entry.name));
        const existing = await storage.get('drafts', activeDraftId);
        fileRestorePending.forEach(name => {
            const selected = entries.some(entry =>
                entry.name === name && entry.value instanceof Blob && entry.value.size > 0
            );
            if (selected) {
                fileRestorePending.delete(name);
                return;
            }
            entries = entries.filter(entry => entry.name !== name);
            entries.push(...(existing?.fields || []).filter(entry =>
                entry.name === name && entry.value instanceof Blob && entry.value.size > 0
            ));
        });
        if (!meaningful(entries)) {
            const queued = await storage.get('outbox', activeDraftId);
            if (queued) {
                if (recordStatus || sessionList) await refreshDashboard();
                return;
            }
            await storage.remove('drafts', activeDraftId);
            setRecordStatus('draft', 'Not saved yet');
            if (sessionList) await refreshDashboard();
            return;
        }

        if (stopping) return;
        const draft = {
            id: activeDraftId,
            userId,
            kind: form.dataset.offlineForm,
            checkType: form.dataset.offlineCheckType || '',
            label: form.dataset.offlineLabel || 'Saved form',
            room: form.dataset.offlineRoom || '',
            url: form.dataset.offlineUrl || location.pathname,
            fields: entries,
            createdAt: existing?.createdAt || Date.now(),
            updatedAt: Date.now(),
        };
        await storage.put('drafts', draft);
        setRecordStatus('saved', 'Saved on this device');
        if (!existing) notifyToast('Draft saved on this device.', 'success');
        if (sessionList) await refreshDashboard();
    }

    function saveDraft() {
        const pending = draftSaveQueue.then(saveDraftNow);
        draftSaveQueue = pending.catch(() => {});
        return pending;
    }

    function queueDraftSave() {
        if (!form || restoring) return;
        clearTimeout(savingTimer);
        savingTimer = setTimeout(() => saveDraft().catch(showStorageError), 180);
    }

    async function restoreDraft(draft) {
        const fieldsByName = new Map();
        draft.fields.forEach(entry => {
            const values = fieldsByName.get(entry.name) || [];
            values.push(entry);
            fieldsByName.set(entry.name, values);
        });
        const controls = [...form.elements];
        controls.forEach(control => {
            if (!control.name || excludedDraftFields.has(control.name)) return;
            const saved = fieldsByName.get(control.name);
            if (!saved) return;
            if (control.type === 'radio' || control.type === 'checkbox') {
                control.checked = saved.some(entry => String(entry.value) === control.value);
            } else if (control.type === 'file') {
                const savedFiles = saved.filter(entry => entry.value instanceof Blob);
                if (!savedFiles.length) return;
                if (typeof DataTransfer === 'undefined' || typeof File === 'undefined') {
                    fileRestorePending.add(control.name);
                    setNotice('Saved photos cannot be restored by this browser. Please choose them again.');
                    return;
                }
                const transfer = new DataTransfer();
                savedFiles.forEach(entry => {
                    transfer.items.add(new File(
                        [entry.value],
                        entry.filename || 'photo.jpg',
                        { type: entry.value.type || 'image/jpeg' }
                    ));
                });
                control.files = transfer.files;
            } else if (control.type !== 'file') {
                control.value = saved[0].value;
            }
        });

        const draftField = form.querySelector('[name="offline_draft_id"]');
        const submissionField = form.querySelector('[name="offline_submission_id"]');
        const queued = await storage.get('outbox', draft.id);
        if (draftField) draftField.value = draft.id;
        if (submissionField && queued) submissionField.value = draft.id;

        const signatureLoads = [...form.querySelectorAll('[data-signature-pad]')].map(canvas => {
            const key = canvas.dataset.signaturePad;
            const signature = fieldsByName.get(key)?.[0]?.value;
            return signature && canvas._restoreSignature
                ? canvas._restoreSignature(signature)
                : Promise.resolve();
        });
        await Promise.all(signatureLoads);
        form.dispatchEvent(new Event('change', { bubbles: true }));
        form.dispatchEvent(new Event('input', { bubbles: true }));
    }

    async function initializeForm() {
        if (!form || !userId) return;
        const draftField = form.querySelector('[name="offline_draft_id"]');
        const submissionField = form.querySelector('[name="offline_submission_id"]');
        const resumeId = new URLSearchParams(location.search).get('resume');
        const postedId = draftField?.value || '';
        activeDraftId = idPattern.test(resumeId || '') ? resumeId : (
            idPattern.test(postedId) ? postedId : newId()
        );
        const currentUrl = new URL(location.href);
        currentUrl.searchParams.set('resume', activeDraftId);
        history.replaceState(null, '', `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`);
        if (draftField) draftField.value = activeDraftId;
        const userField = form.querySelector('[name="offline_user_id"]');
        if (userField) userField.value = userId;
        if (submissionField) submissionField.value = activeDraftId;
        const stopButton = form.querySelector('[data-stop-check]');
        if (stopButton) {
            stopButton.hidden = false;
            stopButton.addEventListener('click', async () => {
                if (!(await window.HVRConfirm(
                    stopButton.dataset.stopMessage || 'Stop this check and discard its saved data?',
                    'Stop and discard',
                ))) return;
                stopping = true;
                clearTimeout(savingTimer);
                stopButton.disabled = true;
                form.querySelectorAll('[type="submit"]').forEach(button => { button.disabled = true; });
                try {
                    await clearCompleted(activeDraftId);
                    location.assign(stopButton.dataset.stopUrl || '/dashboard');
                } catch (error) {
                    stopping = false;
                    stopButton.disabled = false;
                    form.querySelectorAll('[type="submit"]').forEach(button => { button.disabled = false; });
                    showStorageError(error);
                }
            });
        }

        if (resumeId && resumeId === activeDraftId) {
            restoring = true;
            try {
                if (storage) {
                    const draft = await storage.get('drafts', activeDraftId);
                    if (draft && String(draft.userId) === String(userId)) {
                        const submitButtons = [...form.querySelectorAll('[type="submit"]')];
                        submitButtons.forEach(button => { button.disabled = true; });
                        await restoreDraft(draft);
                        submitButtons.forEach(button => { button.disabled = false; });
                        if (submissionField && await storage.get('outbox', activeDraftId)) {
                            submissionField.value = activeDraftId;
                        }
                    }
                }
            } catch (error) {
                form.querySelectorAll('[type="submit"]').forEach(button => { button.disabled = false; });
                showStorageError(error);
            } finally {
                restoring = false;
            }
            const currentUrl = new URL(location.href);
            const needsReview = currentUrl.searchParams.has('review');
            currentUrl.searchParams.delete('review');
            history.replaceState(null, '', `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`);
            if (needsReview) setNotice('Please review the saved answers and submit again.');
        } else if (storage) {
            await saveDraft().catch(showStorageError);
        }

        form.addEventListener('input', queueDraftSave);
        form.addEventListener('change', () => {
            form.parentElement.querySelector('[data-submit-error]')?.remove();
            clearTimeout(savingTimer);
            saveDraft().catch(showStorageError);
        });
        form.addEventListener('input', () => {
            form.parentElement.querySelector('[data-submit-error]')?.remove();
        });
        const navigationLinks = new Set([
            ...(form.closest('.check-form-page')?.querySelectorAll('a[href]') || []),
            ...document.querySelectorAll('.mbar a[href], .sidebar a[href]'),
        ]);
        navigationLinks.forEach(link => {
            link.addEventListener('click', event => {
                if (event.defaultPrevented || event.button !== 0
                    || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey
                    || link.target || link.hasAttribute('download')) return;
                const target = new URL(link.href, location.href);
                if (target.origin !== location.origin) return;
                event.preventDefault();
                link.setAttribute('aria-disabled', 'true');
                clearTimeout(savingTimer);
                saveDraft()
                    .then(() => location.assign(link.href))
                    .catch(error => {
                        link.removeAttribute('aria-disabled');
                        showStorageError(error);
                    });
            });
        });
        form.addEventListener('submit', event => {
            if (stopping) {
                event.preventDefault();
                return;
            }
            if (event.defaultPrevented) return;
            fileRestorePending.forEach(name => {
                const control = form.querySelector(`[name="${CSS.escape(name)}"]`);
                if (control?.files.length) fileRestorePending.delete(name);
            });
            if (fileRestorePending.size) {
                event.preventDefault();
                setNotice('Choose the saved photos again before submitting this check.');
                return;
            }
            event.preventDefault();
            if (submissionPending) return;
            submissionPending = true;
            const submitButtons = [...form.querySelectorAll('[type="submit"]')];
            submitButtons.forEach(button => {
                button.disabled = true;
                button.classList.add('is-loading');
                button.setAttribute('aria-busy', 'true');
            });
            const submit = navigator.onLine ? submitOnline() : enqueueSubmission();
            submit
                .catch(showStorageError)
                .finally(() => {
                    submissionPending = false;
                    submitButtons.forEach(button => {
                        button.disabled = false;
                        button.classList.remove('is-loading');
                        button.removeAttribute('aria-busy');
                    });
                });
        });
        window.addEventListener('pagehide', () => {
            clearTimeout(savingTimer);
            if (!submissionCompleted) saveDraft().catch(showStorageError);
        });
    }

    async function submitOnline() {
        if (!form || !activeDraftId) {
            setNotice('This page cannot submit your check. Refresh it and try again.');
            return;
        }
        const submissionField = form.querySelector('[name="offline_submission_id"]');
        const userField = form.querySelector('[name="offline_user_id"]');
        if (submissionField) submissionField.value = activeDraftId;
        if (userField) userField.value = userId;
        if (storage) {
            try {
                await saveDraft();
            } catch (error) {
                showStorageError(error);
            }
        }

        try {
            const entries = await submissionEntries(serializeForm(form), activeDraftId);
            const response = await fetch(form.dataset.offlineUrl || location.pathname, {
                method: 'POST',
                body: formDataFromEntries(entries),
                credentials: 'same-origin',
                cache: 'no-store',
            });
            if (response.redirected) {
                if (response.ok && isSuccessfulRedirect({ kind: form.dataset.offlineForm }, response)) {
                    await completeSubmission(activeDraftId);
                }
                location.assign(response.url);
                return;
            }
            if (response.status === 400) {
                showSubmissionError(await rejectedSubmissionMessage(response));
                return;
            }
            if (response.status >= 500) {
                await enqueueSubmission();
                return;
            }
            showSubmissionError(await rejectedSubmissionMessage(response));
        } catch (error) {
            console.warn('Submission could not reach the server; saving it for sync.', error);
            await enqueueSubmission();
        }
    }

    async function enqueueSubmission() {
        if (!form || !storage || !userId) {
            setNotice('This page cannot save offline. Keep it open until the connection returns.');
            return;
        }
        const draftField = form.querySelector('[name="offline_draft_id"]');
        const submissionField = form.querySelector('[name="offline_submission_id"]');
        const userField = form.querySelector('[name="offline_user_id"]');
        if (draftField) draftField.value = activeDraftId;
        if (submissionField) submissionField.value = activeDraftId;
        if (userField) userField.value = userId;

        await saveDraft();
        const existing = await storage.get('outbox', activeDraftId);
        const item = {
            id: activeDraftId,
            userId,
            kind: form.dataset.offlineForm,
            url: form.dataset.offlineUrl || location.pathname,
            fields: serializeForm(form),
            state: 'pending',
            createdAt: existing?.createdAt || Date.now(),
            updatedAt: Date.now(),
        };
        await storage.put('outbox', item);
        setRecordStatus('queued', 'Queued to sync');
        setNotice('Saved on this device. It will sync automatically when you reconnect.');
        notifyToast(existing
            ? 'The saved record is queued and will sync when you reconnect.'
            : 'Your record is queued on this device and will sync when you reconnect.', 'success');
        await refreshDashboard();
        await registerBackgroundSync();
    }

    function isSuccessfulRedirect(item, response) {
        if (!response.redirected) return false;
        const target = new URL(response.url, location.origin);
        if (target.origin !== location.origin) return false;
        if (item.kind === 'check') return /^\/checks\/\d+\/report$/.test(target.pathname);
        return target.pathname === '/dashboard';
    }

    async function processOutbox() {
        if (!storage || !userId || !navigator.onLine || syncing) return;
        syncing = true;
        try {
            await refreshDashboard();
            const items = (await storage.all('outbox'))
                .filter(item => String(item.userId) === String(userId)
                    && ['pending', 'needs-login', 'account-mismatch'].includes(item.state))
                .sort((left, right) => left.createdAt - right.createdAt);
            for (const item of items) {
                try {
                    refreshOutboxSecurityFields(item);
                    if (item.kind === 'check') {
                        const entries = await submissionEntries(item.fields, item.id);
                        if (entries !== item.fields) {
                            item.fields = entries;
                            await storage.put('outbox', item);
                        }
                    }
                    const response = await fetch(item.url, {
                        method: 'POST',
                        body: formDataFromEntries(item.fields),
                        credentials: 'same-origin',
                        cache: 'no-store',
                    });
                    if (response.ok && isSuccessfulRedirect(item, response)) {
                        await completeSubmission(item.id);
                        syncFailureNotified = false;
                        if (activeDraftId !== item.id) notifyToast('A saved record synced successfully.', 'success');
                        if (activeDraftId === item.id) {
                            location.assign(response.url);
                            return;
                        }
                        continue;
                    }

                    if (response.status >= 500) throw new Error(`Sync returned ${response.status}.`);
                    const state = new URL(response.url, location.origin).pathname === '/login'
                        ? 'needs-login'
                        : response.status === 403 ? 'account-mismatch' : 'needs-review';
                    item.state = state;
                    item.updatedAt = Date.now();
                    await storage.put('outbox', item);
                    if (state === 'needs-review') notifyToast('A saved record needs review before it can sync.', 'warning');
                    else if (state === 'needs-login') notifyToast('Sign in again to sync your saved record.', 'warning');
                    else if (state === 'account-mismatch') notifyToast('This saved record belongs to a different account.', 'error');
                } catch (error) {
                    console.warn('Offline record sync will be retried.', error);
                    if (!syncFailureNotified) {
                        notifyToast('Sync could not finish. Your saved record is still on this device.', 'warning');
                        syncFailureNotified = true;
                    }
                    break;
                }
            }
        } catch (error) {
            showStorageError(error);
        } finally {
            syncing = false;
            await refreshDashboard().catch(showStorageError);
        }
    }

    async function registerBackgroundSync() {
        if (!('serviceWorker' in navigator)) return;
        try {
            registration = registration || await navigator.serviceWorker.ready;
            if (registration.sync) await registration.sync.register('hvr-maintenance-outbox');
        } catch (error) {
            console.warn('Background sync could not be registered; sync will retry when the app is open.', error);
        }
    }

    async function initializeServiceWorker() {
        if (!('serviceWorker' in navigator)) return;
        try {
            registration = await navigator.serviceWorker.register('/service-worker.js');
            navigator.serviceWorker.addEventListener('message', event => {
                const message = event.data || {};
                if (message.type === 'OUTBOX_SYNCED' && activeDraftId === message.id && message.url) {
                    completeSubmission(message.id)
                        .then(() => location.assign(message.url))
                        .catch(showStorageError);
                    return;
                }
                if (message.type === 'OUTBOX_SYNCED') {
                    refreshDashboard().catch(showStorageError);
                    return;
                }
                if (message.type === 'OUTBOX_UPDATED') refreshDashboard().catch(showStorageError);
            });
            await registerBackgroundSync();
        } catch (error) {
            console.warn('Offline app shell could not be installed.', error);
        }
    }

    async function prepareLogout(event) {
        const logoutForm = event.currentTarget;
        if (logoutForm.dataset.offlineLogoutComplete === 'true') return;
        event.preventDefault();
        if (logoutForm.dataset.offlineLogoutPending === 'true') return;
        logoutForm.dataset.offlineLogoutPending = 'true';

        try {
            clearTimeout(savingTimer);
            if (form && activeDraftId) await saveDraft();
            if (storage && userId) {
                const [drafts, outbox] = await Promise.all([
                    storage.all('drafts'),
                    storage.all('outbox'),
                ]);
                const unsyncedIds = new Set(
                    [...drafts, ...outbox]
                        .filter(record => String(record.userId) === String(userId))
                        .map(record => record.id)
                );
                if (unsyncedIds.size && !(await window.HVRConfirm(
                    `Signing out will delete ${unsyncedIds.size} unsynced record${unsyncedIds.size === 1 ? '' : 's'} from this device, including saved signatures and photos. Continue?`,
                    'Sign out and delete',
                ))) return;

                stopping = true;
                await storage.removeUserData(userId);
            }
            logoutForm.dataset.offlineLogoutComplete = 'true';
            logoutForm.requestSubmit();
        } catch (error) {
            showStorageError(error);
        } finally {
            delete logoutForm.dataset.offlineLogoutPending;
        }
    }

    async function init() {
        initializeServiceWorker();
        if (!userId) return;
        try {
            const pageParams = new URLSearchParams(location.search);
            const completedId = pageParams.get('completed');
            if (completedId) {
                await clearCompleted(completedId);
                const currentUrl = new URL(location.href);
                currentUrl.searchParams.delete('completed');
                history.replaceState(null, '', `${currentUrl.pathname}${currentUrl.search}${currentUrl.hash}`);
            }
            await refreshDashboard();
        } catch (error) {
            showStorageError(error);
        }
        await initializeForm().catch(showStorageError);
        await processOutbox();
    }

    sessionToggle?.addEventListener('click', () => {
        sessionsExpanded = !sessionsExpanded;
        refreshDashboard().catch(showStorageError);
    });

    window.addEventListener('pageshow', () => {
        refreshDashboard().catch(showStorageError);
    });
    window.addEventListener('offline', () => refreshDashboard().catch(showStorageError));
    document.querySelectorAll('form[data-offline-logout]').forEach(logoutForm => {
        logoutForm.addEventListener('submit', prepareLogout);
    });
    window.addEventListener('online', () => {
        setNotice('Connection restored. Syncing saved records…');
        notifyToast('Connection restored. Syncing saved records…', 'success');
        processOutbox();
    });
    document.addEventListener('visibilitychange', () => {
        if (document.visibilityState !== 'visible') return;
        refreshDashboard().catch(showStorageError);
        if (navigator.onLine) processOutbox();
    });
    init();
})();
