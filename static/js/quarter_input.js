/**
 * TYSA Score - Quarter Point (0.25) Controlled Input Helper
 * Enforces strict real-time entry: only multiples of 0.25 allowed.
 * Blocks invalid keystrokes, characters, paste data, and decimal places > 2.
 * Provides +/- 0.25 stepper capability and preserves min/max bounds.
 */

window.TYSAQuarterInput = (function () {
    /**
     * Checks if a string or number represents a valid final quarter-point value
     */
    function isValidQuarter(valStr) {
        if (valStr === '' || valStr === null || valStr === undefined) return false;
        const num = Number(valStr);
        if (isNaN(num)) return false;
        // Check decimal portion
        const decPart = (num * 4);
        return Math.abs(decPart - Math.round(decPart)) < 0.00001;
    }

    /**
     * Checks if an in-progress string during live typing could lead to a valid quarter point.
     * E.g. "", "7", "7.", "7.2", "7.5", "7.7", "7.0", "7.25", "7.50", "7.75", "7.00"
     */
    function isValidIntermediate(str, min, max) {
        if (str === '') return true;
        // Only allow digits and optional single decimal point
        if (!/^\d*(\.\d*)?$/.test(str)) return false;
        if (str === '.') return false; // Must start with a digit

        const parts = str.split('.');
        const intPart = parseInt(parts[0], 10);
        if (isNaN(intPart)) return false;

        // If integer exceeds max, block
        if (intPart > max) return false;

        if (parts.length === 1) {
            // Just integer typing
            return intPart <= max;
        }

        const decPart = parts[1];
        // Cannot have more than 2 decimal digits
        if (decPart.length > 2) return false;

        if (decPart.length === 1) {
            // First decimal digit must be 0, 2, 5, or 7
            return ['0', '2', '5', '7'].includes(decPart);
        }

        if (decPart.length === 2) {
            // Two decimal digits must be 00, 25, 50, 75
            return ['00', '25', '50', '75'].includes(decPart);
        }

        return true;
    }

    /**
     * Attach strict 0.25 controls to an input element
     */
    function attach(input, options) {
        if (!input || input._quarterAttached) return;
        input._quarterAttached = true;

        const min = (options && typeof options.min === 'number') ? options.min : (parseFloat(input.min) || 0.0);
        const max = (options && typeof options.max === 'number') ? options.max : (parseFloat(input.max) || 10.0);
        const onChange = (options && typeof options.onChange === 'function') ? options.onChange : null;

        // Convert input type to text with inputmode="decimal" so browsers don't do weird internal step filtering
        // while allowing mobile decimal numpads
        input.setAttribute('inputmode', 'decimal');
        input.setAttribute('autocomplete', 'off');
        input.setAttribute('spellcheck', 'false');

        // Store last known valid value
        let lastValidValue = input.value || '';
        if (isValidQuarter(lastValidValue)) {
            let num = parseFloat(lastValidValue);
            if (num < min) num = min;
            if (num > max) num = max;
            lastValidValue = num.toFixed(2);
            input.value = lastValidValue;
        } else {
            // Keep empty if unentered or blank
            input.value = '';
            lastValidValue = '';
        }

        // 1. Keydown filter
        input.addEventListener('keydown', function (e) {
            if (input.disabled || input.readOnly) return;

            // Allow control/nav keys
            const navKeys = [
                'Backspace', 'Delete', 'Tab', 'Escape', 'Enter',
                'ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown',
                'Home', 'End'
            ];
            if (navKeys.includes(e.key) || e.ctrlKey || e.metaKey || e.altKey) {
                // If arrow up or down pressed, adjust by 0.25
                if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    step(input, 0.25, min, max, onChange);
                } else if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    step(input, -0.25, min, max, onChange);
                }
                return;
            }

            // Only allow digits '0'-'9' and '.'
            if (!/[\d\.]/.test(e.key)) {
                e.preventDefault();
                return;
            }

            // Simulate next value
            const start = input.selectionStart || 0;
            const end = input.selectionEnd || 0;
            const currentVal = input.value;
            const nextVal = currentVal.slice(0, start) + e.key + currentVal.slice(end);

            if (!isValidIntermediate(nextVal, min, max)) {
                e.preventDefault();
            }
        });

        // 2. Paste filter
        input.addEventListener('paste', function (e) {
            if (input.disabled || input.readOnly) return;
            e.preventDefault();
            const pastedText = (e.clipboardData || window.clipboardData).getData('text').trim();
            const start = input.selectionStart || 0;
            const end = input.selectionEnd || 0;
            const currentVal = input.value;
            const candidate = currentVal.slice(0, start) + pastedText + currentVal.slice(end);

            // If candidate is a valid quarter point within range
            if (isValidQuarter(candidate)) {
                let num = parseFloat(candidate);
                if (num >= min && num <= max) {
                    input.value = num.toFixed(2);
                    lastValidValue = input.value;
                    if (onChange) onChange(parseFloat(input.value));
                    input.dispatchEvent(new Event('input', { bubbles: true }));
                    return;
                }
            }
            // If candidate is an intermediate valid value
            if (isValidIntermediate(candidate, min, max)) {
                input.value = candidate;
                lastValidValue = candidate;
                if (onChange) onChange(parseFloat(input.value) || 0);
                input.dispatchEvent(new Event('input', { bubbles: true }));
            }
        });

        // 3. Input event: safety backup if any invalid text slipped through (e.g. speech input, autocomplete)
        input.addEventListener('input', function () {
            const val = input.value;
            if (val === '') {
                // Valid empty state during editing
                return;
            }
            if (!isValidIntermediate(val, min, max)) {
                // Revert to last valid
                input.value = lastValidValue;
            } else {
                lastValidValue = val;
            }
        });

        // 4. Blur event: normalize and format to clean 2-decimal format only if non-empty
        input.addEventListener('blur', function () {
            let val = input.value.trim();
            if (val === '') {
                // Do NOT convert empty into 0.00: preserve blank unentered state
                input.value = '';
                lastValidValue = '';
                if (onChange) onChange(null);
                input.dispatchEvent(new Event('change', { bubbles: true }));
                return;
            }
            let num = parseFloat(val);
            if (isNaN(num)) {
                if (lastValidValue !== '') {
                    num = parseFloat(lastValidValue);
                } else {
                    input.value = '';
                    lastValidValue = '';
                    if (onChange) onChange(null);
                    input.dispatchEvent(new Event('change', { bubbles: true }));
                    return;
                }
            }
            // Clamp
            if (num < min) num = min;
            if (num > max) num = max;

            // Snap to nearest 0.25 if slightly off due to float math
            num = Math.round(num * 4) / 4;
            input.value = num.toFixed(2);
            lastValidValue = input.value;
            if (onChange) onChange(parseFloat(input.value));
            input.dispatchEvent(new Event('change', { bubbles: true }));
        });
    }

    /**
     * Stepper function to add/subtract 0.25
     */
    function step(input, delta, min, max, onChange) {
        if (!input || input.disabled || input.readOnly) return;
        let current = parseFloat(input.value);
        if (isNaN(current)) {
            // If field was blank, stepping up starts from 0.00
            current = 0.0;
        }

        // Current snapped
        current = Math.round(current * 4) / 4;
        let next = current + delta;
        next = Math.round(next * 4) / 4;

        if (next < min) next = min;
        if (next > max) next = max;

        input.value = next.toFixed(2);
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
        if (onChange) onChange(next);
    }

    return {
        attach: attach,
        step: step,
        isValidQuarter: isValidQuarter
    };
})();
