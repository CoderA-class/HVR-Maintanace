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
    let canEditFiles = false;
    try {
        canEditFiles = typeof DataTransfer !== 'undefined' && Boolean(new DataTransfer());
    } catch {
        canEditFiles = false;
    }
    let previewUrls = [];
    let uploadIndex = 0;

    function assignFiles(input, files) {
        const transfer = new DataTransfer();
        files.forEach(file => transfer.items.add(file));
        input.files = transfer.files;
        filesByInput.set(input, [...input.files]);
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
        input.addEventListener('change', () => {
            const selected = [...input.files];
            if (canEditFiles) {
                assignFiles(input, [...(filesByInput.get(input) || []), ...selected]);
            } else {
                filesByInput.set(input, selected);
            }
            renderPreviews();
        });
    });

    form.addEventListener('change', event => {
        if (event.target !== form) return;
        inputs.forEach(input => filesByInput.set(input, [...input.files]));
        renderPreviews();
    });
    window.addEventListener('pagehide', () => previewUrls.forEach(url => URL.revokeObjectURL(url)));
    renderPreviews();
})();
