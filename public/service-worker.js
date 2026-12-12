importScripts('/static/JS/offline-store.js?v=e7f67183d8afaa2d');

const CACHE_NAME = 'hvr-static-vercel-v1';
const CACHED_ASSETS = [
    '/static/offline.html?v=4c4e4b36a609cb85',
    '/static/css/offline.css?v=482fa0ca0f4e292c',
    '/static/JS/offline-page.js?v=f0e5476344f43a19',
];

self.addEventListener('install', event => {
    event.waitUntil(
        caches.open(CACHE_NAME)
            .then(cache => cache.addAll(CACHED_ASSETS))
            .then(() => self.skipWaiting())
    );
});

self.addEventListener('activate', event => {
    event.waitUntil(
        caches.keys()
            .then(keys => Promise.all(
                keys.filter(key => key.startsWith('hvr-static-') && key !== CACHE_NAME)
                    .map(key => caches.delete(key))
            ))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', event => {
    const request = event.request;
    if (request.method !== 'GET' || new URL(request.url).origin !== self.location.origin) return;

    const url = new URL(request.url);
    if (url.pathname.startsWith('/floorplans/')) {
        event.respondWith(
            caches.open(CACHE_NAME).then(async cache => {
                const cached = await cache.match(request);
                const network = fetch(request).then(async response => {
                    if (response.ok) await cache.put(request, response.clone());
                    return response;
                });
                if (cached) {
                    event.waitUntil(network.catch(() => undefined));
                    return cached;
                }
                return network.catch(() => new Response('This floorplan is unavailable offline.', {
                    status: 503,
                    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
                }));
            })
        );
        return;
    }
    if (url.pathname.startsWith('/static/') || url.pathname.startsWith('/assets/')) {
        event.respondWith(
            caches.open(CACHE_NAME).then(async cache => {
                const cached = await cache.match(request);
                const network = fetch(request).then(async response => {
                    if (response.ok) await cache.put(request, response.clone());
                    return response;
                });
                if (cached) {
                    event.waitUntil(network.catch(() => undefined));
                    return cached;
                }
                return network.catch(() => new Response('This resource is unavailable offline.', {
                    status: 503,
                    headers: { 'Content-Type': 'text/plain; charset=utf-8' },
                }));
            })
        );
        return;
    }

    if (request.mode === 'navigate') {
        event.respondWith(
            fetch(request).catch(async () => {
                const offlinePage = await caches.match('/static/offline.html?v=4c4e4b36a609cb85');
                return offlinePage || new Response(
                    'You are offline. Return to the open form when your connection is restored.',
                    { status: 503, headers: { 'Content-Type': 'text/plain; charset=utf-8' } }
                );
            })
        );
    }
});

function makeFormData(entries) {
    const formData = new FormData();
    const imageNames = new Set(['check_images', 'check_images_camera']);
    entries.forEach(entry => {
        if (imageNames.has(entry.name) && entry.value instanceof Blob && entry.value.size === 0) {
            return;
        }
        if (entry.value instanceof Blob) {
            formData.append(entry.name, entry.value, entry.filename || 'upload');
        } else {
            formData.append(entry.name, String(entry.value));
        }
    });
    return formData;
}

function successPath(item, response) {
    if (!response.redirected) return false;
    const target = new URL(response.url);
    if (target.origin !== self.location.origin) return false;
    return item.kind === 'check'
        ? /^\/checks\/\d+\/report$/.test(target.pathname)
        : target.pathname === '/dashboard';
}

async function notifyClients(message) {
    const clients = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    clients.forEach(client => client.postMessage(message));
}

async function uploadQueuedCheckImages(item) {
    const imageNames = new Set(['check_images', 'check_images_camera']);
    const images = item.fields.filter(entry => imageNames.has(entry.name)
        && entry.value instanceof Blob && entry.value.size > 0);
    if (!images.length) return;

    const csrf = item.fields.find(entry => entry.name === '_csrf')?.value || '';
    const paths = [];
    for (const [imageIndex, image] of images.entries()) {
        const response = await fetch('/checks/images/upload-url', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': String(csrf) },
            body: JSON.stringify({ submission_id: item.id, image_index: imageIndex }),
            credentials: 'include',
            cache: 'no-store',
        });
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Photo upload could not be prepared.');
        if (!result.enabled) return;

        const uploaded = await fetch(result.upload_url, {
            method: 'PUT',
            headers: {
                'apikey': result.api_key,
                'Authorization': `Bearer ${result.api_key}`,
                'Content-Type': 'image/jpeg',
                'x-upsert': 'false',
            },
            body: image.value,
            mode: 'cors',
            credentials: 'omit',
            cache: 'no-store',
        });
        if (!uploaded.ok) throw new Error('A saved photo could not be uploaded.');
        paths.push(result.storage_path);
    }

    item.fields = item.fields.filter(entry => !imageNames.has(entry.name));
    if (paths.length) item.fields.push({ name: 'check_image_paths', value: JSON.stringify(paths) });
    item.updatedAt = Date.now();
    await self.HVROfflineStore.put('outbox', item);
}

async function syncOutbox() {
    const items = (await self.HVROfflineStore.all('outbox'))
        .filter(item => item.state === 'pending' || item.state === 'needs-login')
        .sort((left, right) => left.createdAt - right.createdAt);

    for (const item of items) {
        let response;
        try {
            if (item.kind === 'check') await uploadQueuedCheckImages(item);
            response = await fetch(item.url, {
                method: 'POST',
                body: makeFormData(item.fields),
                credentials: 'include',
                cache: 'no-store',
            });
        } catch (error) {
            console.warn('Offline record sync will be retried.', error);
            throw error;
        }

        if (response.ok && successPath(item, response)) {
            await Promise.all([
                self.HVROfflineStore.remove('outbox', item.id),
                self.HVROfflineStore.remove('drafts', item.id),
            ]);
            await notifyClients({ type: 'OUTBOX_SYNCED', id: item.id, url: response.url });
            continue;
        }

        if (response.status >= 500) {
            throw new Error(`Offline record sync returned ${response.status}.`);
        }
        const finalPath = new URL(response.url, self.location.origin).pathname;
        item.state = finalPath === '/login'
            ? 'needs-login'
            : response.status === 403 ? 'account-mismatch' : 'needs-review';
        item.updatedAt = Date.now();
        await self.HVROfflineStore.put('outbox', item);
        await notifyClients({ type: 'OUTBOX_UPDATED', id: item.id });
    }
}

self.addEventListener('sync', event => {
    if (event.tag === 'hvr-maintenance-outbox') event.waitUntil(syncOutbox());
});
