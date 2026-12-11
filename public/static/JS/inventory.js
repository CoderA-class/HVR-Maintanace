(() => {
    const tabs = [...document.querySelectorAll('[data-inventory-tab]')];
    const panels = [...document.querySelectorAll('[data-inventory-panel]')];
    if (!tabs.length || !panels.length) return;

    function selectTab(name, focus = false) {
        tabs.forEach(tab => {
            const selected = tab.dataset.inventoryTab === name;
            tab.setAttribute('aria-selected', String(selected));
            tab.tabIndex = selected ? 0 : -1;
            if (selected && focus) tab.focus();
        });
        panels.forEach(panel => { panel.hidden = panel.dataset.inventoryPanel !== name; });
    }

    tabs.forEach((tab, index) => {
        tab.addEventListener('click', () => selectTab(tab.dataset.inventoryTab));
        tab.addEventListener('keydown', event => {
            if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
            event.preventDefault();
            const nextIndex = event.key === 'Home' ? 0
                : event.key === 'End' ? tabs.length - 1
                    : (index + (event.key === 'ArrowRight' ? 1 : -1) + tabs.length) % tabs.length;
            selectTab(tabs[nextIndex].dataset.inventoryTab, true);
        });
    });

    const requestedTab = window.location.hash.slice(1);
    selectTab(tabs.some(tab => tab.dataset.inventoryTab === requestedTab) ? requestedTab : 'catalogue');

    const search = document.querySelector('[data-inventory-search]');
    search?.addEventListener('input', () => {
        const query = search.value.trim().toLocaleLowerCase();
        document.querySelectorAll('[data-inventory-row]').forEach(row => {
            row.hidden = !row.dataset.searchText.includes(query);
        });
    });

    const editDialog = document.getElementById('inventory-edit-modal');
    const editForm = document.querySelector('[data-inventory-edit-form]');
    const editName = document.querySelector('[data-inventory-edit-name]');
    const editDescription = document.querySelector('[data-inventory-edit-description]');
    document.querySelectorAll('[data-inventory-edit]').forEach(button => {
        button.addEventListener('click', () => {
            if (!editDialog || !editForm || !editName || !editDescription) return;
            editForm.action = button.dataset.editUrl;
            editName.value = button.dataset.itemName || '';
            editDescription.value = button.dataset.itemDescription || '';
            editDialog.showModal();
            editName.focus();
        });
    });

    const section = document.querySelector('[data-inventory-filter="section"]');
    const floor = document.querySelector('[data-inventory-filter="floor"]');
    const problems = document.querySelector('[data-inventory-filter="problems"]');
    const exportLink = document.querySelector('[data-inventory-export]');
    function filterOverview() {
        document.querySelectorAll('[data-inventory-discrepancy]').forEach(row => {
            const matchesSection = !section?.value || row.dataset.section === section.value;
            const matchesFloor = !floor?.value || row.dataset.floor === floor.value;
            const matchesProblems = !problems?.checked || row.dataset.problem === 'true';
            row.hidden = !(matchesSection && matchesFloor && matchesProblems);
        });
        if (exportLink) {
            const url = new URL(exportLink.href, window.location.origin);
            if (section?.value) url.searchParams.set('section', section.value);
            else url.searchParams.delete('section');
            if (floor?.value) url.searchParams.set('floor', floor.value);
            else url.searchParams.delete('floor');
            if (problems?.checked) url.searchParams.set('problems', '1');
            else url.searchParams.delete('problems');
            exportLink.href = url.toString();
        }
    }
    [section, floor, problems].forEach(control => control?.addEventListener('change', filterOverview));

    document.querySelectorAll('[data-select-room-group]').forEach(selectAll => {
        const checkboxes = [...document.querySelectorAll('[data-room-group]')]
            .filter(checkbox => checkbox.dataset.roomGroup === selectAll.dataset.selectRoomGroup);
        selectAll.addEventListener('change', () => {
            checkboxes.forEach(checkbox => { checkbox.checked = selectAll.checked; });
        });
        checkboxes.forEach(checkbox => checkbox.addEventListener('change', () => {
            selectAll.checked = checkboxes.length > 0 && checkboxes.every(item => item.checked);
            selectAll.indeterminate = !selectAll.checked && checkboxes.some(item => item.checked);
        }));
    });
})();