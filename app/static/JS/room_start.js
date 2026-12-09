(() => {
    const dialog = document.getElementById('room-choice-modal');
    if (!dialog || !dialog.open) return;

    dialog.close();
    dialog.showModal();
    dialog.querySelector('a')?.focus();
    dialog.addEventListener('cancel', event => event.preventDefault());
})();
