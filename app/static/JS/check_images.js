(() => {
    const form = document.querySelector('.check-form');
    if (!form) return;

    const inputs = [...form.querySelectorAll('[data-check-image-input]')];
    const feedback = form.querySelector('[data-check-image-feedback]');
    const previews = form.querySelector('[data-check-image-previews]');
    const filesByInput = new Map(inputs.map(input => [input, [...input.files]]));
    const maxFiles = 4;
    const maxBytes = 5 * 1024 * 1024;
    const allowedTypes = new Set(['image/jpeg', 'image/png', 'image/webp']);
    const canEditFiles = typeof DataTransfer !== 'undefined';
    let previewUrls = [];

    function assignFiles(input, files) {
        const transfer = new DataTransfer();
        files.forEach(file => transfer.items.add(file));
        input.files = transfer.files;
        filesByInput.set(input, [...input.files]);
    }

    function renderPreviews() {
        previewUrls.forEach(url => URL.revokeObjectURL(url));
        previewUrls = [];
        previews.replaceChildren();

        const files = inputs.flatMap(input => filesByInput.get(input) || []);
        let error = '';
        if (files.length > maxFiles) {
            error = `Choose no more than ${maxFiles} images.`;
        } else {
            const oversized = files.some(file => file.size > maxBytes);
            const unsupported = files.some(file => file.type && !allowedTypes.has(file.type));
            if (oversized) error = 'Each image must be 5 MB or smaller.';
            else if (unsupported) error = 'Choose JPEG, PNG, or WebP images.';
        }

        inputs.forEach(input => input.setCustomValidity(error));
        if (!files.length) {
            feedback.textContent = 'No images selected. Photos are saved with the submitted report.';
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
                if (file.type.startsWith('image/')) {
                    const image = document.createElement('img');
                    const url = URL.createObjectURL(file);
                    previewUrls.push(url);
                    image.src = url;
                    image.alt = '';
                    card.append(image);
                }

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
            const combined = [...(filesByInput.get(input) || []), ...input.files];
            try {
                if (!canEditFiles) throw new Error('File editing is unavailable.');
                assignFiles(input, combined);
                renderPreviews();
            } catch {
                filesByInput.set(input, [...input.files]);
                renderPreviews();
                feedback.textContent = 'Choose all images in one selection; this browser cannot combine selections or remove individual images.';
            }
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
