(() => {
    const tabs = [...document.querySelectorAll('[data-checklist-tab]')];
    const panels = [...document.querySelectorAll('[data-checklist-panel]')];
    if (!tabs.length || !panels.length) return;

    const selectTab = (name, focus = false) => {
        tabs.forEach(tab => {
            const selected = tab.dataset.checklistTab === name;
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
            if (selected && focus) tab.focus();
        });
        panels.forEach(panel => { panel.hidden = panel.dataset.checklistPanel !== name; });
    };

    tabs.forEach((tab, index) => {
        tab.addEventListener('click', () => selectTab(tab.dataset.checklistTab));
        tab.addEventListener('keydown', event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const next = event.key === 'Home' ? 0 : event.key === 'End' ? tabs.length - 1
                : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
            selectTab(tabs[next].dataset.checklistTab, true);
        });
    });

    const requestedView = window.location.hash.slice(1);
    const initialTab = requestedView.startsWith('inspection') ? 'inspection' : 'condition';
    selectTab(initialTab);
    const addDialog = document.getElementById(requestedView);
    if (addDialog?.showModal && requestedView.endsWith('-add')) {
        addDialog.showModal();
        addDialog.querySelector('[data-checklist-fast-add]')?.focus({ preventScroll: true });
    }

    const search = document.querySelector('[data-checklist-search]');
    search?.addEventListener('input', () => {
        const query = search.value.trim().toLocaleLowerCase();
        document.querySelectorAll('[data-checklist-row]').forEach(row => {
            row.hidden = !row.dataset.searchText.includes(query);
        });
        document.querySelectorAll('[data-checklist-category]').forEach(categoryGroup => {
            const hasVisibleRows = [...categoryGroup.querySelectorAll('[data-checklist-row]')]
                .some(row => !row.hidden);
            categoryGroup.hidden = query.length > 0 && !hasVisibleRows;
        });
    });

    let draggedRow = null;
    function saveOrder(tbody, category = '', movedItemId = 0, sourceCategory = '') {
        const rows = [...tbody.querySelectorAll('[data-checklist-sortable]')];
        const formData = new FormData();
        formData.set('_csrf', document.querySelector('input[name="_csrf"]')?.value || '');
        formData.set('action', rows[0]?.dataset.checklistSortable === 'inspection' ? 'reorder_inspection' : 'reorder_condition');
        if (category) formData.set('category', category);
        if (movedItemId) {
            formData.set('moved_item_id', String(movedItemId));
            formData.set('source_category', sourceCategory);
        }
        rows.forEach(row => formData.append('item_ids', row.dataset.itemId));
        return fetch(window.location.pathname, {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            body: formData,
        }).then(response => {
            if (!response.ok) throw new Error('Order update was rejected.');
            window.HVRToast?.('Checklist order saved.', 'success');
        }).catch(() => {
            window.HVRToast?.('Checklist order could not be saved. Refresh the page to restore the saved order.', 'error');
            window.setTimeout(() => window.location.reload(), 1800);
        });
    }

    document.querySelectorAll('[data-checklist-drag]').forEach(handle => {
        handle.addEventListener('dragstart', event => {
            draggedRow = handle.closest('[data-checklist-sortable]');
            if (!draggedRow) return;
            draggedRow.classList.add('is-dragging');
            event.dataTransfer.effectAllowed = 'move';
            event.dataTransfer.setData('text/plain', draggedRow.dataset.itemId);
        });
        handle.addEventListener('dragend', () => {
            draggedRow?.classList.remove('is-dragging');
            draggedRow = null;
        });
    });

    document.querySelectorAll('[data-checklist-sortable]').forEach(row => {
        row.addEventListener('dragover', event => {
            if (!draggedRow || draggedRow === row || draggedRow.dataset.checklistSortable !== row.dataset.checklistSortable) return;
            if (row.dataset.checklistSortable === 'inspection' && draggedRow.dataset.category !== row.dataset.category) return;
            event.preventDefault();
            const rect = row.getBoundingClientRect();
            row.parentElement.insertBefore(draggedRow, event.clientY < rect.top + rect.height / 2 ? row : row.nextSibling);
        });
        row.addEventListener('drop', event => {
            if (!draggedRow || draggedRow.dataset.checklistSortable !== row.dataset.checklistSortable) return;
            if (row.dataset.checklistSortable === 'inspection' && draggedRow.dataset.category !== row.dataset.category) return;
            event.preventDefault();
            const tbody = row.closest('tbody');
            saveOrder(tbody, draggedRow.dataset.category || '');
        });
    });

    document.querySelectorAll('[data-checklist-category]').forEach(categoryGroup => {
        categoryGroup.addEventListener('dragover', event => {
            if (!draggedRow || draggedRow.dataset.checklistSortable !== 'inspection') return;
            event.preventDefault();
            event.dataTransfer.dropEffect = 'move';
        });
        categoryGroup.addEventListener('drop', event => {
            if (!draggedRow || draggedRow.dataset.checklistSortable !== 'inspection') return;
            const oldCategory = draggedRow.dataset.category;
            const newCategory = categoryGroup.dataset.checklistCategory;
            if (oldCategory === newCategory) return;
            event.preventDefault();
            const targetBody = categoryGroup.querySelector('tbody');
            if (!targetBody) return;
            const movedItemId = draggedRow.dataset.itemId;
            targetBody.append(draggedRow);
            draggedRow.dataset.category = newCategory;
            draggedRow.querySelectorAll('input[name="category"]').forEach(input => { input.value = newCategory; });
            saveOrder(targetBody, newCategory, movedItemId, oldCategory);
        });
    });
})();