(() => {
    const form = document.querySelector('.check-form');
    if (!form) return;

    const progress = document.getElementById('check-progress');
    const progressLabel = document.getElementById('check-progress-label');
    function syncInspectionNotes() {
        form.querySelectorAll('.inspection-item').forEach(item => {
            const selected = item.querySelector('input[type="radio"]:checked');
            const note = item.querySelector('.inspection-note');
            if (note) note.hidden = selected?.value !== 'FAIL';
        });
    }

    function syncInventoryCounts() {
        form.querySelectorAll('.inventory-check-item').forEach(item => {
            const selected = item.querySelector('input[type="radio"]:checked');
            const count = item.querySelector('.inventory-count');
            const input = count?.querySelector('input[type="number"]');
            const yes = selected?.value === 'YES';
            if (count) count.hidden = !yes;
            if (input) {
                input.required = yes;
                if (!yes) input.value = '';
            }
        });
    }

    function updateProgress() {
        const required = [...form.querySelectorAll('[required]')];
        const radioNames = new Set(
            required.filter(input => input.type === 'radio').map(input => input.name)
        );
        const nonRadio = required.filter(input => input.type !== 'radio');
        const total = radioNames.size + nonRadio.length;
        const answeredRadios = [...radioNames].filter(name =>
            form.querySelector(`input[type="radio"][name="${CSS.escape(name)}"]:checked`)
        ).length;
        const answeredOther = nonRadio.filter(input => input.value.trim() !== '').length;
        const signatures = [...form.querySelectorAll('[data-signature-pad]')];
        const answeredSignatures = signatures.filter(canvas => canvas._signatureState?.isSigned()).length;
        const answered = answeredRadios + answeredOther + answeredSignatures;
        const requiredTotal = total + signatures.length;

        progress.max = Math.max(requiredTotal, 1);
        progress.value = answered;
        progressLabel.textContent = requiredTotal
            ? `${answered} of ${requiredTotal} required items complete`
            : 'No required items';
    }

    form.querySelectorAll('.quantity-step').forEach(button => {
        button.addEventListener('click', () => {
            const input = document.getElementById(button.dataset.target);
            if (!input) return;
            const current = input.value === '' ? 0 : Number(input.value);
            const min = Number(input.min || 0);
            const max = Number(input.max || 99999);
            const next = Math.min(max, Math.max(min, current + Number(button.dataset.step)));
            input.value = String(next);
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
        });
    });

    form.addEventListener('change', () => {
        syncInspectionNotes();
        syncInventoryCounts();
        updateProgress();
    });
    form.addEventListener('input', updateProgress);

    syncInspectionNotes();
    syncInventoryCounts();
    updateProgress();
})();
