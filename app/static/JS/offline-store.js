(() => {
    const databaseName = 'hvr-maintenance-offline';
    const databaseVersion = 1;
    let databasePromise;

    function openDatabase() {
        if (databasePromise) return databasePromise;
        if (!('indexedDB' in self)) {
            return Promise.reject(new Error('IndexedDB is unavailable in this browser.'));
        }
        databasePromise = new Promise((resolve, reject) => {
            const request = indexedDB.open(databaseName, databaseVersion);
            request.onupgradeneeded = () => {
                const database = request.result;
                if (!database.objectStoreNames.contains('drafts')) {
                    database.createObjectStore('drafts', { keyPath: 'id' });
                }
                if (!database.objectStoreNames.contains('outbox')) {
                    database.createObjectStore('outbox', { keyPath: 'id' });
                }
            };
            request.onsuccess = () => {
                const database = request.result;
                database.onversionchange = () => {
                    database.close();
                    databasePromise = null;
                };
                resolve(database);
            };
            request.onerror = () => {
                databasePromise = null;
                reject(request.error || new Error('Could not open offline storage.'));
            };
            request.onblocked = () => {
                reject(new Error('Offline storage is blocked by another open tab.'));
            };
        });
        return databasePromise;
    }

    function readStore(name, operation) {
        return openDatabase().then(database => new Promise((resolve, reject) => {
            const transaction = database.transaction(name, 'readonly');
            const request = operation(transaction.objectStore(name));
            let result;
            request.onsuccess = () => { result = request.result; };
            request.onerror = () => reject(request.error || new Error(`Could not read ${name}.`));
            transaction.oncomplete = () => resolve(result);
            transaction.onerror = () => reject(transaction.error || new Error(`Could not read ${name}.`));
            transaction.onabort = () => reject(transaction.error || new Error(`Could not read ${name}.`));
        }));
    }

    function writeStore(name, operation) {
        return openDatabase().then(database => new Promise((resolve, reject) => {
            const transaction = database.transaction(name, 'readwrite');
            operation(transaction.objectStore(name));
            transaction.oncomplete = () => resolve();
            transaction.onerror = () => reject(transaction.error || new Error(`Could not update ${name}.`));
            transaction.onabort = () => reject(transaction.error || new Error(`Could not update ${name}.`));
        }));
    }

    async function removeUserData(userId) {
        const stores = ['drafts', 'outbox'];
        await Promise.all(stores.map(async name => {
            const records = await readStore(name, store => store.getAll());
            const ownedIds = records
                .filter(record => String(record.userId) === String(userId))
                .map(record => record.id);
            await Promise.all(ownedIds.map(id => writeStore(name, store => store.delete(id))));
        }));
    }

    self.HVROfflineStore = Object.freeze({
        all: name => readStore(name, store => store.getAll()),
        get: (name, id) => readStore(name, store => store.get(id)),
        put: (name, value) => writeStore(name, store => store.put(value)),
        remove: (name, id) => writeStore(name, store => store.delete(id)),
        removeUserData,
    });
})();
