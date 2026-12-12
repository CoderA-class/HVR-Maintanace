(() => {
    const form = document.querySelector('.check-form');
    if (!form) return;

    const inputs = [...form.querySelectorAll('[data-check-image-input]')];
    const feedback = form.querySelector('[data-check-image-feedback]');
    const emptyFeedback = feedback.textContent.trim();
    const previews = form.querySelector('[data-check-image-previews]');
    const filesByInput = new Map(inputs.map(input => [input, [...input.files]]));
    const maxFiles = 4;
    const maxBytes = 5 * 1024 * 1024;
    const canEditFiles = typeof DataTransfer !== 'undefined';
    let previewUrls = [];
    let pendingPreparation = 0;
    let uploadIndex = 0;

    function assignFiles(input, files) {
        const transfer = new DataTransfer();
        files.forEach(file => transfer.items.add(file));
        input.files = transfer.files;
        filesByInput.set(input, [...input.files]);
    }

    async function prepareImage(file) {
        if (file.size > maxBytes) {
            throw new Error('Each image must be 5 MB or smaller.');
        }
        if (file.type && !file.type.startsWith('image/')) {
            throw new Error('Choose image files only.');
        }
        if (typeof createImageBitmap !== 'function') {
            throw new Error('This browser cannot prepare photos for secure upload. Use a recent browser and try again.');
        }
        const bitmap = await createImageBitmap(file);
        const scale = Math.min(1, 1920 / Math.max(bitmap.width, bitmap.height));
        const canvas = document.createElement('canvas');
        canvas.width = Math.max(1, Math.round(bitmap.width * scale));
        canvas.height = Math.max(1, Math.round(bitmap.height * scale));
        const context = canvas.getContext('2d');
        if (!context) {
            bitmap.close?.();
            throw new Error('This browser cannot prepare photos for secure upload.');
        }
        context.drawImage(bitmap, 0, 0, canvas.width, canvas.height);
        bitmap.close?.();
        const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', 0.82));
        if (!blob || blob.size > maxBytes) {
            throw new Error('A prepared photo is larger than 5 MB. Choose a smaller image.');
        }
        return new File([blob], 'photo.jpg', { type: 'image/jpeg', lastModified: Date.now() });
    }

    function renderPreviews() {
        previewUrls.forEach(url => URL.revokeObjectURL(url));
        previewUrls = [];
        uploadIndex = 0;
        previews.replaceChildren();

        const files = inputs.flatMap(input => filesByInput.get(input) || []);
        let error = '';
        if (files.length > maxFiles) {
            error = `Choose no more than ${maxFiles} images.`;
        } else {
            const oversized = files.some(file => file.size > maxBytes);
            const unsupported = files.some(file => file.type && !file.type.startsWith('image/'));
            if (oversized) error = 'Each image must be 5 MB or smaller.';
            else if (unsupported) error = 'Choose image files only.';
        }

        inputs.forEach(input => input.setCustomValidity(error));
        if (!files.length) {
            feedback.textContent = emptyFeedback;
            feedback.classList.remove('form-error');
            return;
        }
        feedback.textContent = error || `${files.length} image${files.length === 1 ? '' : 's'} selected.`;
        feedback.classList.toggle('form-error', Boolean(error));

        inputs.forEach(input => {
            const selected = filesByInput.get(input) || [];
            selected.forEach((file, index) => {
                const card = document.createElement('article');
                card.className = 'check-image-preview';
                card.dataset.uploadIndex = String(uploadIndex++);
                if (file.type.startsWith('image/')) {
                    const image = document.createElement('img');
                    const url = URL.createObjectURL(file);
                    previewUrls.push(url);
                    image.src = url;
                    image.alt = '';
                    card.append(image);
                }
                const uploadProgress = document.createElement('progress');
                uploadProgress.className = 'check-image-upload-progress';
                uploadProgress.max = 100;
                uploadProgress.value = 0;
                uploadProgress.hidden = true;
                uploadProgress.setAttribute('aria-label', `Upload progress for image ${index + 1}`);
                const uploadStatus = document.createElement('span');
                uploadStatus.className = 'check-image-upload-status';
                uploadStatus.setAttribute('role', 'status');
                const retry = document.createElement('button');
                retry.type = 'button';
                retry.className = 'btn small check-image-retry';
                retry.textContent = 'Retry upload';
                retry.hidden = true;
                retry.addEventListener('click', () => form.requestSubmit());
                card.append(uploadProgress, uploadStatus, retry);

                if (canEditFiles) {
                    const remove = document.createElement('button');
                    remove.type = 'button';
                    remove.className = 'icon-btn check-image-remove';
                    remove.setAttribute('aria-label', 'Remove image');
                    remove.innerHTML = '<svg aria-hidden="true"><use href="#i-close"></use></svg>';
                    remove.addEventListener('click', () => {
                        assignFiles(input, selected.filter((_, fileIndex) => fileIndex !== index));
                        form.dispatchEvent(new Event('change', { bubbles: true }));
                    });
                    card.append(remove);
                }
                previews.append(card);
            });
        });
    }

    inputs.forEach(input => {
        input.addEventListener('change', async () => {
            const combined = [...(filesByInput.get(input) || []), ...input.files];
            pendingPreparation += 1;
            try {
                if (!canEditFiles) throw new Error('File editing is unavailable.');
                if (combined.length > maxFiles) throw new Error(`Choose no more than ${maxFiles} images.`);
                const normalized = await Promise.all(combined.map(prepareImage));
                assignFiles(input, normalized);
                renderPreviews();
            } catch (error) {
                filesByInput.set(input, [...input.files]);
                renderPreviews();
                feedback.textContent = error.message || 'The selected photos could not be prepared. Choose them again.';
                feedback.classList.add('form-error');
                input.setCustomValidity(feedback.textContent);
            } finally {
                pendingPreparation -= 1;
            }
        });
    });
    form.addEventListener('submit', event => {
        if (pendingPreparation > 0) {
            event.preventDefault();
            feedback.textContent = 'Wait for photo preparation to finish, then submit again.';
            feedback.classList.add('form-error');
        }
    }, true);

    form.addEventListener('change', event => {
        if (event.target !== form) return;
        inputs.forEach(input => filesByInput.set(input, [...input.files]));
        renderPreviews();
    });
    window.addEventListener('pagehide', () => previewUrls.forEach(url => URL.revokeObjectURL(url)));
    renderPreviews();
})();
