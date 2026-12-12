(() => {
    function initSignaturePads(form) {
        const canvases = [...form.querySelectorAll('[data-signature-pad]')];
        if (!canvases.length) return;

        canvases.forEach(canvas => {
            const key = canvas.dataset.signaturePad;
            const value = form.querySelector(`[data-signature-value="${key}"]`);
            const context = canvas.getContext('2d');
            let drawing = false;
            let activeStroke = null;
            const strokes = [];
            let touched = Boolean(value?.value);
            let savedImage = null;

            function drawStrokes(bounds) {
                for (const stroke of strokes) {
                    if (!stroke.length) continue;
                    context.beginPath();
                    context.moveTo(stroke[0].x * bounds.width, stroke[0].y * bounds.height);
                    for (let index = 1; index < stroke.length; index += 1) {
                        context.lineTo(stroke[index].x * bounds.width, stroke[index].y * bounds.height);
                    }
                    if (stroke.length === 1) {
                        context.lineTo(
                            stroke[0].x * bounds.width + 0.1,
                            stroke[0].y * bounds.height + 0.1
                        );
                    }
                    context.stroke();
                }
            }

            function redrawCanvas() {
                const bounds = canvas.getBoundingClientRect();
                if (!bounds.width) return;
                const ratio = Math.min(Math.max(window.devicePixelRatio || 1, 1), 2);
                const width = Math.round(bounds.width * ratio);
                const height = Math.round(bounds.height * ratio);
                if (canvas.width !== width || canvas.height !== height) {
                    canvas.width = width;
                    canvas.height = height;
                }
                context.setTransform(ratio, 0, 0, ratio, 0, 0);
                context.fillStyle = '#fff';
                context.fillRect(0, 0, bounds.width, bounds.height);
                context.strokeStyle = '#172b4d';
                context.lineWidth = 2.4;
                context.lineCap = 'round';
                context.lineJoin = 'round';
                if (savedImage?.complete && savedImage.naturalWidth) {
                    context.drawImage(savedImage, 0, 0, bounds.width, bounds.height);
                }
                drawStrokes(bounds);
            }

            function prepareCanvas() {
                const bounds = canvas.getBoundingClientRect();
                if (!bounds.width) return;
                const ratio = Math.min(Math.max(window.devicePixelRatio || 1, 1), 2);
                const width = Math.round(bounds.width * ratio);
                const height = Math.round(bounds.height * ratio);
                if (canvas.width === width && canvas.height === height) return;
                redrawCanvas();
            }

            function point(event) {
                const bounds = canvas.getBoundingClientRect();
                return {
                    x: Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)),
                    y: Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)),
                };
            }

            canvas.addEventListener('pointerdown', event => {
                if (!event.isPrimary || (event.pointerType === 'mouse' && event.button !== 0)) return;
                event.preventDefault();
                const bounds = canvas.getBoundingClientRect();
                const ratio = Math.min(Math.max(window.devicePixelRatio || 1, 1), 2);
                if (
                    canvas.width !== Math.round(bounds.width * ratio)
                    || canvas.height !== Math.round(bounds.height * ratio)
                ) prepareCanvas();
                drawing = true;
                touched = true;
                if (canvas.setPointerCapture) canvas.setPointerCapture(event.pointerId);
                activeStroke = [point(event)];
                strokes.push(activeStroke);
                redrawCanvas();
            });
            canvas.addEventListener('pointermove', event => {
                if (!drawing) return;
                event.preventDefault();
                activeStroke.push(point(event));
                redrawCanvas();
            });
            const stopDrawing = () => {
                if (!drawing) return;
                drawing = false;
                activeStroke = null;
                if (value) value.value = canvas.toDataURL('image/png');
                canvas.dispatchEvent(new Event('input', { bubbles: true }));
            };
            canvas.addEventListener('pointerup', stopDrawing);
            canvas.addEventListener('pointercancel', stopDrawing);
            canvas.addEventListener('lostpointercapture', stopDrawing);
            form.querySelector(`[data-signature-clear="${key}"]`)?.addEventListener('click', () => {
                strokes.length = 0;
                savedImage = null;
                touched = false;
                if (value) value.value = '';
                redrawCanvas();
                canvas.dispatchEvent(new Event('input', { bubbles: true }));
            });
            if (value?.value) {
                savedImage = new Image();
                savedImage.onload = redrawCanvas;
                savedImage.src = value.value;
            }
            canvas._signatureState = { value, isSigned: () => touched };
            canvas._restoreSignature = data => new Promise(resolve => {
                if (
                    typeof data !== 'string'
                    || data.length > 133_366
                    || !data.startsWith('data:image/png;base64,')
                ) {
                    resolve(false);
                    return;
                }
                savedImage = new Image();
                savedImage.onload = () => {
                    touched = true;
                    redrawCanvas();
                    resolve(true);
                };
                savedImage.onerror = () => {
                    savedImage = null;
                    touched = false;
                    if (value) value.value = '';
                    redrawCanvas();
                    resolve(false);
                };
                if (value) value.value = data;
                savedImage.src = data;
            });
            canvas.closest('details')?.addEventListener('toggle', prepareCanvas);
            canvas._prepareSignatureCanvas = redrawCanvas;
            redrawCanvas();
            if ('ResizeObserver' in window) {
                const observer = new ResizeObserver(prepareCanvas);
                observer.observe(canvas);
                canvas._signatureResizeObserver = observer;
            }
        });

        form.addEventListener('submit', event => {
            let firstMissing = null;
            canvases.forEach(canvas => {
                const state = canvas._signatureState;
                if (!state?.isSigned()) {
                    firstMissing ||= canvas;
                } else if (state.value) {
                    state.value.value = canvas.toDataURL('image/png');
                }
            });
            if (firstMissing) {
                event.preventDefault();
                firstMissing.focus();
                window.HVRToast?.(
                    form.dataset.missingSignatureMessage || 'Please draw both required signatures before submitting.',
                    'warning'
                );
            }
        });

        window.addEventListener('resize', () => {
            canvases.forEach(canvas => canvas._prepareSignatureCanvas());
        });
    }

    window.initSignaturePads = initSignaturePads;
    document.querySelectorAll('[data-signature-form]').forEach(initSignaturePads);
})();
