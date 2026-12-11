(() => {
    const body = document.body;
    const pendingForms = new WeakSet();
    const confirmationPendingForms = new WeakSet();
    const formValidationErrors = new WeakMap();
    const formValidationSummaries = new WeakMap();
    let validationErrorSequence = 0;
    const actionConfirmationDialog = document.getElementById('action-confirm-dialog');
    const actionConfirmationMessage = document.getElementById('action-confirm-message');
    const actionConfirmationButton = document.getElementById('action-confirm-accept');

    function confirmSensitiveAction(message, buttonLabel) {
        if (!actionConfirmationDialog?.showModal || !actionConfirmationMessage || !actionConfirmationButton) {
            return Promise.resolve(false);
        }
        actionConfirmationMessage.textContent = message;
        actionConfirmationButton.textContent = buttonLabel;
        actionConfirmationDialog.returnValue = '';
        return new Promise(resolve => {
            actionConfirmationDialog.addEventListener(
                'close',
                () => resolve(actionConfirmationDialog.returnValue === 'confirm'),
                { once: true },
            );
            actionConfirmationDialog.showModal();
        });
    }

    window.HVRConfirm = confirmSensitiveAction;

    function setupToast(toast, onAction) {
        const dismiss = () => toast.remove();
        const closeButton = toast.querySelector('.toast-dismiss');
        closeButton?.addEventListener('click', dismiss);
        let timeout = null;
        let remaining = 6000;
        let startedAt = 0;
        const persistent = toast.dataset.persistent === 'true' || toast.classList.contains('toast-error');
        const pause = () => {
            if (!timeout) return;
            clearTimeout(timeout);
            timeout = null;
            remaining -= Date.now() - startedAt;
        };
        const resume = () => {
            if (persistent || timeout || toast.matches(':hover') || toast.contains(document.activeElement)) return;
            startedAt = Date.now();
            timeout = window.setTimeout(dismiss, Math.max(0, remaining));
        };
        toast.addEventListener('mouseenter', pause);
        toast.addEventListener('mouseleave', resume);
        toast.addEventListener('focusin', pause);
        toast.addEventListener('focusout', resume);
        if (typeof onAction === 'function') {
            const action = toast.querySelector('[data-toast-action]');
            action?.addEventListener('click', () => {
                onAction();
                dismiss();
            });
        }
        resume();
    }

    window.HVRToast = (message, variant = 'info', options = {}) => {
        const stack = document.getElementById('toast-stack');
        if (!stack) return null;
        const toast = document.createElement('div');
        const isError = variant === 'error';
        toast.className = `toast toast-${variant}`;
        toast.setAttribute('role', isError ? 'alert' : 'status');
        if (isError) toast.dataset.persistent = 'true';
        const text = document.createElement('span');
        text.textContent = message;
        toast.append(text);
        if (options.actionLabel && typeof options.onAction === 'function') {
            const action = document.createElement('button');
            action.type = 'button';
            action.className = 'toast-action';
            action.dataset.toastAction = '';
            action.textContent = options.actionLabel;
            toast.append(action);
        }
        const close = document.createElement('button');
        close.type = 'button';
        close.className = 'toast-dismiss';
        close.setAttribute('aria-label', 'Dismiss notification');
        close.textContent = '×';
        toast.append(close);
        stack.append(toast);
        setupToast(toast, options.onAction);
        return toast;
    };

    actionConfirmationDialog?.addEventListener('click', event => {
        if (event.target === actionConfirmationDialog) actionConfirmationDialog.close('cancel');
    });

    document.querySelectorAll('[data-print-page]').forEach(button => {
        button.addEventListener('click', () => window.print());
    });
    document.querySelectorAll('a[download]').forEach(link => {
        link.addEventListener('click', () => window.HVRToast?.('Your download is starting.', 'info'));
    });

    document.querySelectorAll('[data-password-toggle]').forEach(button => {
        const input = document.getElementById(button.dataset.passwordToggle);
        if (!input) return;
        button.addEventListener('click', () => {
            const showing = input.type === 'password';
            const passwordLabel = input.name === 'password_confirm' ? 'confirmation password' : 'password';
            input.type = showing ? 'text' : 'password';
            const toggleLabel = button.querySelector('[data-password-toggle-label]');
            if (toggleLabel) toggleLabel.textContent = showing ? 'Hide' : 'Show';
            else button.textContent = showing ? 'Hide' : 'Show';
            button.setAttribute('aria-label', `${showing ? 'Hide' : 'Show'} ${passwordLabel}`);
            button.setAttribute('title', `${showing ? 'Hide' : 'Show'} ${passwordLabel}`);
            button.setAttribute('aria-pressed', String(showing));
            input.focus({ preventScroll: true });
        });
    });

    const loginPassword = document.getElementById('password');
    const capsLockWarning = document.getElementById('caps-lock-warning');
    loginPassword?.addEventListener('keyup', event => {
        capsLockWarning.hidden = !event.getModifierState('CapsLock');
    });

    function validationGroup(field) {
        if (field.type !== 'radio' || !field.name || !field.form) return [field];
        return [...field.form.elements].filter(control => control.type === 'radio' && control.name === field.name);
    }

    function validationLabel(field) {
        const legend = field.closest('fieldset')?.querySelector('legend')?.textContent.trim();
        const label = field.closest('label.field')?.querySelector(':scope > span')?.textContent.trim();
        return legend || label || field.labels?.[0]?.textContent.trim() || field.name || 'This field';
    }

    function validationMessage(field, label) {
        if (field.validity.customError) return field.validationMessage;
        if (field.validity.valueMissing) {
            if (field.type === 'checkbox') return 'Select this option to continue.';
            if (field.type === 'radio') return 'Choose an option to continue.';
            if (field.tagName === 'SELECT') return `Choose an option for ${label.toLowerCase()}.`;
            if (field.type === 'file') return 'Select a file to continue.';
            return `Enter your ${label.toLowerCase()}.`;
        }
        if (field.validity.typeMismatch && field.type === 'email') return 'Enter a valid email address.';
        if (field.validity.typeMismatch && field.type === 'url') return 'Enter a valid web address.';
        if (field.validity.tooShort) return `Enter at least ${field.minLength} characters.`;
        if (field.validity.tooLong) return `Use no more than ${field.maxLength} characters.`;
        if (field.validity.rangeUnderflow) return `Enter a value no lower than ${field.min}.`;
        if (field.validity.rangeOverflow) return `Enter a value no higher than ${field.max}.`;
        if (field.validity.patternMismatch) return field.title || `Use the requested format for ${label.toLowerCase()}.`;
        return 'Check this value and try again.';
    }

    function updateValidationSummary(form) {
        const errors = formValidationErrors.get(form);
        if (!errors?.size) {
            formValidationSummaries.get(form)?.remove();
            formValidationSummaries.delete(form);
            return;
        }

        let summary = formValidationSummaries.get(form);
        if (!summary) {
            summary = document.createElement('div');
            summary.className = 'form-error validation-summary';
            summary.setAttribute('role', 'alert');
            summary.setAttribute('aria-live', 'assertive');
            const heading = document.createElement('strong');
            heading.textContent = 'Check these fields before continuing:';
            const list = document.createElement('ul');
            summary.append(heading, list);
            form.before(summary);
            formValidationSummaries.set(form, summary);
        }

        const list = summary.querySelector('ul');
        list.replaceChildren();
        errors.forEach(({ linkTarget, label, message }) => {
            const item = document.createElement('li');
            const link = document.createElement('a');
            link.href = `#${linkTarget.id}`;
            link.textContent = `${label}: ${message.textContent}`;
            item.append(link);
            list.append(item);
        });
    }

    function showValidationError(field) {
        const form = field.form;
        if (form?.matches('.login-form')) return;
        if (!form || !field.willValidate || field.validity.valid) return;
        const group = validationGroup(field);
        const target = group[0];
        if (!target.id) target.id = `form-field-${++validationErrorSequence}`;
        const linkTarget = target.closest('fieldset') || target;
        if (!linkTarget.id) linkTarget.id = `form-group-${++validationErrorSequence}`;
        const addedTabindex = linkTarget !== target && !linkTarget.hasAttribute('tabindex');
        if (addedTabindex) linkTarget.tabIndex = -1;

        let errors = formValidationErrors.get(form);
        if (!errors) {
            errors = new Map();
            formValidationErrors.set(form, errors);
        }

        let entry = errors.get(target);
        if (!entry) {
            const message = document.createElement('p');
            message.className = 'field-error';
            message.id = `${target.id}-error`;
            const anchor = target.closest('fieldset, .field') || target.parentElement;
            anchor?.after(message);
            entry = { target, linkTarget, addedTabindex, group, message, label: validationLabel(target) };
            errors.set(target, entry);
        }
        entry.message.textContent = validationMessage(field, entry.label);
        entry.group.forEach(control => {
            control.setAttribute('aria-invalid', 'true');
            const describedBy = new Set((control.getAttribute('aria-describedby') || '').split(/\s+/).filter(Boolean));
            describedBy.add(entry.message.id);
            control.setAttribute('aria-describedby', [...describedBy].join(' '));
        });
        updateValidationSummary(form);
    }

    function refreshValidationError(field) {
        if (!field?.willValidate || !field.form) return;
        const form = field.form;
        const group = validationGroup(field);
        const target = group[0];
        const errors = formValidationErrors.get(form);
        const entry = errors?.get(target);
        if (!entry) return;
        if (!group.every(control => control.validity.valid)) {
            showValidationError(field);
            return;
        }

        entry.group.forEach(control => {
            control.removeAttribute('aria-invalid');
            const describedBy = (control.getAttribute('aria-describedby') || '').split(/\s+/)
                .filter(id => id && id !== entry.message.id);
            if (describedBy.length) control.setAttribute('aria-describedby', describedBy.join(' '));
            else control.removeAttribute('aria-describedby');
        });
        entry.message.remove();
        if (entry.addedTabindex) entry.linkTarget.removeAttribute('tabindex');
        errors.delete(target);
        updateValidationSummary(form);
    }

    document.querySelectorAll('form[method="post"]').forEach(form => {
        const markDirty = () => {
            if (!form.matches('[data-offline-form]')) form.dataset.dirty = 'true';
        };
        form.addEventListener('input', markDirty);
        form.addEventListener('change', markDirty);
        form.addEventListener('invalid', event => showValidationError(event.target), true);
        form.addEventListener('focusout', event => {
            if (event.target.willValidate && !event.target.validity.valid) showValidationError(event.target);
        });
        form.addEventListener('input', event => refreshValidationError(event.target));
        form.addEventListener('change', event => refreshValidationError(event.target));
        form.addEventListener('reset', () => {
            delete form.dataset.dirty;
            window.setTimeout(() => {
                form.querySelectorAll('input, select, textarea').forEach(refreshValidationError);
            }, 0);
        });

        if (form.matches('.user-modal-form')) {
            const password = form.querySelector('input[name="password"]');
            const confirmation = form.querySelector('input[name="password_confirm"]');
            if (password && confirmation) {
                const validatePasswordPair = () => {
                    let message = '';
                    if (password.value || confirmation.value) {
                        if (!password.value) message = 'Enter a new password to match the confirmation.';
                        else if (!confirmation.value) message = 'Confirm the new password.';
                        else if (password.value !== confirmation.value) message = 'Passwords do not match.';
                    }
                    confirmation.setCustomValidity(message);
                    refreshValidationError(confirmation);
                };
                password.addEventListener('input', validatePasswordPair);
                confirmation.addEventListener('input', validatePasswordPair);
            }
        }
    });

    window.addEventListener('beforeunload', event => {
        const unsavedForm = [...document.querySelectorAll('form[data-dirty="true"]')]
            .some(form => !form.dataset.submitting);
        if (!unsavedForm) return;
        event.preventDefault();
        event.returnValue = '';
    });

    document.addEventListener('submit', event => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || form.method.toLowerCase() !== 'post' || event.defaultPrevented) return;
        if (form.matches('[data-offline-form]')) return;
        if (form.dataset.submitting || pendingForms.has(form)) {
            event.preventDefault();
            return;
        }

        const removals = [...form.querySelectorAll('input[name^="remove_inventory_"]:checked')];
        const roomName = form.closest('.page')?.querySelector('.room-edit-heading h1')?.textContent.trim() || 'this room';
        const confirmations = [];
        if (removals.length) {
            const names = removals.map(input => input.closest('.room-inventory-item')
                ?.querySelector('.room-inventory-item-details strong')?.textContent.trim())
                .filter(Boolean);
            const listedNames = names.length ? names.map(name => `“${name}”`).join(', ') : 'the selected items';
            confirmations.push(`Stop tracking ${listedNames} in ${roomName}? The items remain available for other rooms.`);
        }

        const activeToggle = form.matches('.user-modal-form') && form.dataset.userExisting === 'true'
            ? form.querySelector('input[name="is_active"]')
            : null;
        if (activeToggle?.defaultChecked && !activeToggle.checked) {
            confirmations.push('Deactivate this user account? This person will no longer be able to sign in.');
        }
        const roleSelect = form.matches('.user-modal-form') && form.dataset.userExisting === 'true'
            ? form.querySelector('select[name="role"]')
            : null;
        if (roleSelect && roleSelect.value !== form.dataset.userRole) {
            const nextRole = roleSelect.selectedOptions[0]?.textContent.trim() || roleSelect.value;
            confirmations.push(`Change this user's role to ${nextRole}? Their access to the app will change.`);
        }
        if (confirmations.length && form.dataset.confirmationComplete !== 'true') {
            event.preventDefault();
            if (confirmationPendingForms.has(form)) return;
            confirmationPendingForms.add(form);
            const submitter = event.submitter;
            const confirmLabel = confirmations.length > 1
                ? 'Confirm changes'
                : removals.length
                    ? (removals.length === 1 ? 'Remove item' : 'Remove items')
                    : activeToggle
                        ? 'Deactivate account'
                        : 'Change role';
            confirmSensitiveAction(confirmations.join('\n\n'), confirmLabel).then(confirmed => {
                confirmationPendingForms.delete(form);
                if (!confirmed) return;
                form.dataset.confirmationComplete = 'true';
                if (submitter?.form === form) form.requestSubmit(submitter);
                else form.requestSubmit();
            });
            return;
        }
        if (form.dataset.confirmationComplete === 'true') delete form.dataset.confirmationComplete;

        pendingForms.add(form);
        form.dataset.submitting = 'true';
        form.setAttribute('aria-busy', 'true');

        const submitter = event.submitter;
        if (submitter?.name) {
            const mirror = document.createElement('input');
            mirror.type = 'hidden';
            mirror.name = submitter.name;
            mirror.value = submitter.value;
            mirror.dataset.submitMirror = 'true';
            form.append(mirror);
        }

        form.querySelectorAll('button[type="submit"], input[type="submit"]').forEach(button => {
            if (form.matches('.login-card')) {
                button.dataset.originalLabel = button.textContent;
                button.textContent = 'Signing in…';
            }
            button.disabled = true;
            button.classList.add('is-loading');
            button.setAttribute('aria-busy', 'true');
        });
    });

    window.addEventListener('pageshow', event => {
        if (!event.persisted) return;
        document.querySelectorAll('form[data-submitting="true"]').forEach(form => {
            delete form.dataset.submitting;
            form.removeAttribute('aria-busy');
            form.querySelectorAll('[data-submit-mirror]').forEach(input => input.remove());
            form.querySelectorAll('.is-loading').forEach(button => {
                button.disabled = false;
                button.classList.remove('is-loading');
                button.removeAttribute('aria-busy');
                if (button.dataset.originalLabel) {
                    button.textContent = button.dataset.originalLabel;
                    delete button.dataset.originalLabel;
                }
            });
            pendingForms.delete(form);
        });
    });

    const fullscreenToggle = document.getElementById('fullscreen-toggle');
    const fullscreenIcon = document.getElementById('fullscreen-icon');
    let fullscreenView = false;
    try { fullscreenView = localStorage.getItem('hvr-fullscreen') === 'true'; } catch {}

    function syncFullscreenView() {
        body.classList.toggle('app-fullscreen', fullscreenView);
        fullscreenToggle?.setAttribute('aria-pressed', String(fullscreenView));
        fullscreenToggle?.setAttribute('aria-label', fullscreenView ? 'Exit fullscreen view' : 'Enter fullscreen view');
        fullscreenToggle?.setAttribute('title', fullscreenView ? 'Exit fullscreen view' : 'Enter fullscreen view');
        fullscreenIcon?.setAttribute('href', fullscreenView ? '#i-shrink' : '#i-expand');
    }
    syncFullscreenView();
    fullscreenToggle?.addEventListener('click', () => {
        fullscreenView = !fullscreenView;
        try { localStorage.setItem('hvr-fullscreen', String(fullscreenView)); } catch {}
        syncFullscreenView();
        if (fullscreenView && document.documentElement.requestFullscreen) {
            document.documentElement.requestFullscreen().catch(error => {
                console.warn('Native fullscreen could not be activated; keeping the fullscreen layout.', error);
            });
        } else if (!fullscreenView && document.fullscreenElement) {
            document.exitFullscreen().catch(error => {
                console.warn('Native fullscreen could not be closed.', error);
            });
        }
    });

    const primaryNavigation = document.querySelector('.primary-navigation');
    function revealActiveNavigation() {
        if (!primaryNavigation || !window.matchMedia('(max-width: 900px)').matches) return;
        const activeLink = primaryNavigation.querySelector('.nav-link[aria-current="page"]');
        if (!activeLink) return;
        const navBounds = primaryNavigation.getBoundingClientRect();
        const linkBounds = activeLink.getBoundingClientRect();
        if (linkBounds.left < navBounds.left) {
            primaryNavigation.scrollLeft -= navBounds.left - linkBounds.left;
        } else if (linkBounds.right > navBounds.right) {
            primaryNavigation.scrollLeft += linkBounds.right - navBounds.right;
        }
    }
    requestAnimationFrame(revealActiveNavigation);
    window.addEventListener('resize', revealActiveNavigation);

    // ---- admin workspace tabs ----------------------------------------
    document.querySelectorAll('.admin-tabs').forEach(tablist => {
        const tabs = [...tablist.querySelectorAll('[data-admin-tab]')];
        const panels = [...document.querySelectorAll('[data-admin-panel]')];
        function activate(tab, moveFocus = false) {
            const selected = tab.dataset.adminTab;
            tabs.forEach(item => {
                const active = item === tab;
                item.setAttribute('aria-selected', String(active));
                item.tabIndex = active ? 0 : -1;
            });
            panels.forEach(panel => {
                panel.hidden = panel.dataset.adminPanel !== selected;
            });
            try { localStorage.setItem('hvr-admin-tab', selected); } catch {}
            if (moveFocus) tab.focus();
        }
        tabs.forEach((tab, index) => {
            tab.addEventListener('click', () => activate(tab));
            tab.addEventListener('keydown', event => {
                let nextIndex;
                if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
                else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
                else if (event.key === 'Home') nextIndex = 0;
                else if (event.key === 'End') nextIndex = tabs.length - 1;
                else return;
                event.preventDefault();
                activate(tabs[nextIndex], true);
            });
        });
        let remembered;
        try { remembered = localStorage.getItem('hvr-admin-tab'); } catch {}
        const initial = tabs.find(tab => tab.dataset.adminTab === remembered)
            || tabs.find(tab => tab.getAttribute('aria-selected') === 'true')
            || tabs[0];
        if (initial) activate(initial);
    });

    // ---- user editor dialog ------------------------------------------
    const userModal = document.getElementById('user-modal');
    document.querySelectorAll('[data-open-user-modal]').forEach(button => {
        button.addEventListener('click', () => userModal?.showModal());
    });
    document.querySelectorAll('[data-close-user-modal]').forEach(button => {
        button.addEventListener('click', () => userModal?.close());
    });
    if (userModal?.dataset.open === 'true') userModal.showModal();
    userModal?.addEventListener('click', event => {
        if (event.target === userModal) userModal.close();
    });

    // ---- page filter and search dialogs -------------------------------
    let activePopup = null;
    function closePopup(returnFocus = false) {
        if (!activePopup) return;
        const { popup, trigger } = activePopup;
        if (popup.open) popup.close();
        trigger.setAttribute('aria-expanded', 'false');
        activePopup = null;
        if (returnFocus) trigger.focus();
    }

    document.querySelectorAll('[data-popup-trigger]').forEach(trigger => {
        const popup = document.getElementById(trigger.dataset.popupTrigger);
        if (!popup || typeof popup.showModal !== 'function') return;

        trigger.addEventListener('click', () => {
            if (activePopup?.popup === popup) {
                closePopup();
                return;
            }
            closePopup();
            popup.showModal();
            trigger.setAttribute('aria-expanded', 'true');
            activePopup = { popup, trigger };
            popup.querySelector('input, select, textarea')?.focus();
        });

        popup.addEventListener('close', () => {
            trigger.setAttribute('aria-expanded', 'false');
            if (activePopup?.popup === popup) activePopup = null;
        });
        popup.addEventListener('click', event => {
            if (event.target === popup) closePopup(true);
        });
    });
    document.querySelectorAll('[data-dialog-close]').forEach(button => {
        button.addEventListener('click', () => button.closest('dialog')?.close());
    });
    document.querySelectorAll('dialog[data-app-dialog]').forEach(dialog => {
        if (dialog.dataset.open === 'true') dialog.showModal();
        dialog.addEventListener('click', event => {
            if (event.target === dialog) dialog.close();
        });
    });
    document.querySelectorAll('[data-popup-close]').forEach(button => {
        button.addEventListener('click', () => {
            if (activePopup?.popup === button.closest('dialog')) closePopup(true);
        });
    });
    document.querySelectorAll('[data-dialog-open]').forEach(button => {
        button.addEventListener('click', () => {
            document.getElementById(button.dataset.dialogOpen)?.showModal();
        });
    });
    // ---- room category tabs ------------------------------------------
    const roomTabs = [...document.querySelectorAll('button[role="tab"][data-room-category]')];
    const managedRooms = [...document.querySelectorAll('.managed-room-card')];
    const roomCategoryEmpty = document.getElementById('room-category-empty');
    const roomExpandControls = document.getElementById('room-expand-controls');
    const roomExpandButton = document.getElementById('room-expand-button');
    const roomExpandCount = document.getElementById('room-expand-count');
    const roomMobileView = window.matchMedia('(max-width: 900px)');
    let activeRoomCategory = roomTabs.find(tab => tab.getAttribute('aria-selected') === 'true')?.dataset.roomCategory;
    let roomListExpanded = false;

    function renderManagedRooms() {
        if (!activeRoomCategory) return;
        const matchingRooms = managedRooms.filter(room => room.dataset.roomCategory === activeRoomCategory);
        const visibleCount = roomMobileView.matches && !roomListExpanded ? 5 : matchingRooms.length;
        managedRooms.forEach(room => {
            const categoryMatches = room.dataset.roomCategory === activeRoomCategory;
            room.hidden = !categoryMatches || matchingRooms.indexOf(room) >= visibleCount;
        });
        if (roomCategoryEmpty) roomCategoryEmpty.hidden = matchingRooms.length > 0 || managedRooms.length === 0;
        if (roomExpandControls && roomExpandButton) {
            roomExpandControls.hidden = !roomMobileView.matches || matchingRooms.length <= 5;
            roomExpandButton.textContent = roomListExpanded ? 'Show fewer rooms' : `Show all ${matchingRooms.length} rooms`;
            roomExpandButton.setAttribute('aria-expanded', String(roomListExpanded));
            if (roomExpandCount) roomExpandCount.textContent = `Showing ${Math.min(visibleCount, matchingRooms.length)} of ${matchingRooms.length} rooms`;
        }
    }

    roomTabs.forEach(tab => {
        tab.addEventListener('click', () => {
            activeRoomCategory = tab.dataset.roomCategory;
            roomListExpanded = false;
            roomTabs.forEach(item => item.setAttribute('aria-selected', String(item === tab)));
            renderManagedRooms();
        });
    });
    roomExpandButton?.addEventListener('click', () => {
        roomListExpanded = !roomListExpanded;
        renderManagedRooms();
    });
    const updateRoomListForViewport = () => {
        if (!roomMobileView.matches) roomListExpanded = false;
        renderManagedRooms();
    };
    if (roomMobileView.addEventListener) roomMobileView.addEventListener('change', updateRoomListForViewport);
    else roomMobileView.addListener(updateRoomListForViewport);
    renderManagedRooms();

    document.querySelectorAll('[data-toast]').forEach(toast => setupToast(toast));
    document.querySelectorAll('[data-reload-page]').forEach(button => {
        button.addEventListener('click', () => window.location.reload());
    });

    function createResponsiveTableBrowser(table, rowSelector, itemName) {
        const rows = [...table.querySelectorAll(rowSelector)];
        const tableWrap = table.closest('.table-wrap');
        if (!tableWrap) return null;

        const controls = document.createElement('div');
        controls.className = 'table-browse-controls';

        const count = document.createElement('p');
        count.className = 'table-browse-count';
        count.setAttribute('role', 'status');
        count.setAttribute('aria-live', 'polite');

        const loadMore = document.createElement('button');
        loadMore.type = 'button';
        loadMore.className = 'btn small table-load-more';
        loadMore.textContent = 'Load more';
        loadMore.setAttribute('aria-controls', table.id);

        const pagination = document.createElement('nav');
        pagination.className = 'table-pagination';
        pagination.setAttribute('aria-label', `${itemName[0].toUpperCase()}${itemName.slice(1)} pages`);

        const previous = document.createElement('button');
        previous.type = 'button';
        previous.className = 'btn small';
        previous.textContent = 'Previous';

        const pageNumbers = document.createElement('div');
        pageNumbers.className = 'table-page-numbers';
        pageNumbers.setAttribute('role', 'group');
        pageNumbers.setAttribute('aria-label', 'Page numbers');

        const next = document.createElement('button');
        next.type = 'button';
        next.className = 'btn small';
        next.textContent = 'Next';

        pagination.append(previous, pageNumbers, next);
        controls.append(count, loadMore, pagination);
        tableWrap.insertAdjacentElement('afterend', controls);

        const mobileView = window.matchMedia('(max-width: 900px)');
        const desktopPageSize = 25;
        let matchingRows = rows;
        let currentPage = 1;
        let mobileVisible = 5;

        function render() {
            const isMobile = mobileView.matches;
            const total = matchingRows.length;
            const pageSize = isMobile ? 5 : desktopPageSize;
            const pageCount = Math.max(1, Math.ceil(total / pageSize));
            currentPage = Math.min(currentPage, pageCount);

            const startIndex = isMobile ? 0 : (currentPage - 1) * pageSize;
            const endIndex = isMobile
                ? Math.min(mobileVisible, total)
                : Math.min(startIndex + pageSize, total);
            const indices = new Map(matchingRows.map((row, index) => [row, index]));
            rows.forEach(row => {
                const index = indices.get(row);
                row.hidden = index === undefined || index < startIndex || index >= endIndex;
            });

            controls.hidden = total === 0;
            count.textContent = isMobile
                ? `Showing ${endIndex} of ${total} ${itemName}`
                : `Showing ${total ? startIndex + 1 : 0}–${endIndex} of ${total} ${itemName}`;
            loadMore.hidden = !isMobile || endIndex >= total;
            pagination.hidden = isMobile || pageCount <= 1;
            previous.disabled = currentPage <= 1;
            next.disabled = currentPage >= pageCount;

            pageNumbers.replaceChildren();
            const firstPage = Math.max(1, Math.min(currentPage - 2, pageCount - 4));
            const lastPage = Math.min(pageCount, firstPage + 4);
            for (let page = firstPage; page <= lastPage; page += 1) {
                const button = document.createElement('button');
                button.type = 'button';
                button.className = 'btn small table-page-number';
                button.textContent = String(page);
                button.dataset.page = String(page);
                button.setAttribute('aria-label', `Page ${page}`);
                if (page === currentPage) button.setAttribute('aria-current', 'page');
                pageNumbers.append(button);
            }
        }

        function showRows(nextRows) {
            matchingRows = nextRows;
            currentPage = 1;
            mobileVisible = 5;
            render();
        }

        loadMore.addEventListener('click', () => {
            mobileVisible = Math.min(mobileVisible + 5, matchingRows.length);
            render();
        });
        previous.addEventListener('click', () => {
            currentPage = Math.max(1, currentPage - 1);
            render();
        });
        next.addEventListener('click', () => {
            currentPage = Math.min(Math.ceil(matchingRows.length / desktopPageSize), currentPage + 1);
            render();
        });
        pageNumbers.addEventListener('click', event => {
            const button = event.target.closest('button[data-page]');
            if (!button) return;
            currentPage = Number(button.dataset.page);
            render();
        });

        const resetViewport = () => {
            currentPage = 1;
            mobileVisible = 5;
            render();
        };
        if (mobileView.addEventListener) mobileView.addEventListener('change', resetViewport);
        else mobileView.addListener(resetViewport);

        render();
        return { rows, showRows };
    }

    // ---- rooms page: search + status filter ----
    const search = document.getElementById('room-filter');
    const statusSel = document.getElementById('status-filter');
    const attentionFilter = document.getElementById('attention-filter');
    const table = document.getElementById('rooms-table');
    const roomBrowser = table ? createResponsiveTableBrowser(table, 'tbody tr[data-status]', 'rooms') : null;
    function filterRooms() {
        const q = (search?.value || '').trim().toLowerCase();
        const st = statusSel?.value || '';
        const needsAttention = attentionFilter?.checked || false;
        const matchingRows = (roomBrowser?.rows || []).filter(tr => {
            const okText = !q || tr.textContent.toLowerCase().includes(q);
            const okStatus = !st || tr.dataset.status === st;
            const okAttention = !needsAttention || tr.dataset.status !== 'ok';
            return okText && okStatus && okAttention;
        });
        roomBrowser?.showRows(matchingRows);
    }
    if (table) {
        search?.addEventListener('input', filterRooms);
        statusSel?.addEventListener('change', filterRooms);
        attentionFilter?.addEventListener('change', filterRooms);
        filterRooms();
    }
    // ---- schedule page: show only rooms with something to do ----
    const pending = document.getElementById('pending-filter');
    const scheduleTable = document.getElementById('schedule-table');
    const scheduleSearch = document.getElementById('schedule-search');
    const scheduleBrowser = scheduleTable ? createResponsiveTableBrowser(scheduleTable, 'tbody tr[data-pending]', 'rooms') : null;
    function filterSchedule() {
        const query = (scheduleSearch?.value || '').trim().toLowerCase();
        const onlyPending = pending?.value === 'pending';
        const matchingRows = (scheduleBrowser?.rows || []).filter(row => {
            const matchesQuery = !query || row.textContent.toLowerCase().includes(query);
            const matchesPending = !onlyPending || row.dataset.pending === 'yes';
            return matchesQuery && matchesPending;
        });
        scheduleBrowser?.showRows(matchingRows);
    }
    pending?.addEventListener('change', filterSchedule);
    scheduleSearch?.addEventListener('input', filterSchedule);
    if (scheduleTable) filterSchedule();
    // ---- reports page: add the date range to the download links ----
    document.querySelectorAll('.export-form').forEach(form => {
        form.querySelectorAll('a[data-fmt]').forEach(a => {
            const base = a.getAttribute('href');
            a.addEventListener('click', () => {
                const p = new URLSearchParams();
                const from = form.querySelector('[name=from]')?.value;
                const to = form.querySelector('[name=to]')?.value;
                if (from) p.set('from', from);
                if (to) p.set('to', to);
                a.setAttribute('href', base + (p.toString() ? '?' + p : ''));
            });
        });
    });
})();
