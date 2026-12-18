// Price fields of a position have two states:
//   manual   - typed by the user, never changed by the calculation
//   computed - derived from the manual ones, follows every change
// Emptying a field makes it computed again. Contradicting manual values stop the calculation.
document.addEventListener("DOMContentLoaded", () => {
    const LABELS = {
        ekNet: "EK ohne MwSt", ekGross: "EK mit MwSt",
        markupEur: "Aufschlag €", markupPct: "Aufschlag %",
        vkNet: "VK ohne MwSt", vkGross: "VK mit MwSt",
        discountEur: "Rabatt €", discountPct: "Rabatt %", price: "Preis",
    };
    const round2 = (value) => Math.round((value + Number.EPSILON) * 100) / 100;
    const differs = (a, b) => Math.abs(a - b) > 0.015;

    // Returns all values (including the unrounded net unit price), or null on a contradiction.
    function solve(manual, quantity, vatFactor) {
        const values = {...manual};
        const known = (name) => name in values;
        let ok = true;
        const set = (name, value, exact) => {
            values[name] = exact || name.endsWith("Pct") ? value : round2(value);
        };
        // total = first + second
        const sum = (total, first, second, exact) => () => {
            if (known(first) && known(second)) {
                if (!known(total)) set(total, values[first] + values[second]);
                else if (differs(values[total], values[first] + values[second])) ok = false;
            } else if (known(total) && known(first)) {
                set(second, values[total] - values[first], exact);
            } else if (known(total) && known(second)) {
                set(first, values[total] - values[second], exact);
            }
        };
        // out = base * (offset + slope * percent), or base * offset without a percent field
        const scale = (out, base, offset, percent, slope, exact) => () => {
            const factor = !percent ? offset
                : known(percent) ? offset + slope * values[percent] / 100 : null;
            if (factor !== null && known(base)) {
                if (!known(out)) set(out, values[base] * factor, exact);
                else if (differs(values[out], values[base] * factor)) ok = false;
            } else if (factor !== null && known(out)) {
                if (factor !== 0) set(base, values[out] / factor, exact);
                else if (differs(values[out], 0)) ok = false;
            } else if (percent && known(out) && known(base)) {
                if (values[base] !== 0) set(percent, (values[out] / values[base] - offset) / slope * 100);
                else if (differs(values[out], 0)) ok = false;
            }
        };
        const relations = [
            scale("ekGross", "ekNet", vatFactor),
            scale("vkGross", "vkNet", vatFactor),
            scale("price", "netUnit", quantity * vatFactor, null, 0, true),
            sum("vkNet", "ekNet", "markupEur"),
            scale("markupEur", "ekNet", 0, "markupPct", 1),
            scale("vkNet", "ekNet", 1, "markupPct", 1),
            scale("discountEur", "vkNet", 0, "discountPct", 1),
            sum("vkNet", "discountEur", "netUnit", true),
            scale("netUnit", "vkNet", 1, "discountPct", -1, true),
        ];
        const propagate = () => {
            let before;
            do {
                before = Object.keys(values).length;
                relations.forEach((relation) => relation());
            } while (Object.keys(values).length > before);
        };

        propagate();
        // Only contradictions between manual values count, not ones caused by the defaults below.
        if (!ok || values.discountEur < -0.005) return null;
        const defaults = ["discountEur", "ekNet", "markupPct", "markupEur", "vkNet", "discountPct"];
        defaults.forEach((name) => {
            if (known(name) || (name === "discountEur" && "discountPct" in manual)) return;
            values[name] = 0;
            propagate();
        });
        if (values.discountEur < -0.005) return null;
        Object.keys(LABELS).forEach((name) => { values[name] = values[name] || 0; });
        values.netUnit = values.netUnit || 0;
        return values;
    }

    document.querySelectorAll("[data-cost-calc]").forEach((root) => {
        const vatFactor = 1 + parseFloat(root.dataset.vat) / 100;
        const input = {};
        root.querySelectorAll("[data-field]").forEach((element) => {
            input[element.dataset.field] = element;
        });
        const hidden = (name) => root.querySelector(`input[name="${name}"]`);
        const error = root.querySelector("[data-cost-error]");
        const parse = (text) => Number(text.trim().replace(",", "."));

        // Positions saved before the two states existed: their stored prices count as manual.
        const manual = root.dataset.manual ? JSON.parse(root.dataset.manual) : {};
        const adoptStoredPrices = () => {
            ["ekGross", "vkGross", "discountEur"].forEach((name) => {
                if (parse(input[name].value) !== 0) manual[name] = input[name].value;
            });
        };
        if (!root.dataset.manual) adoptStoredPrices();

        const calculate = () => {
            const quantity = input.quantity.value.trim() ? parse(input.quantity.value) : 1;
            const numbers = {};
            Object.entries(manual).forEach(([name, text]) => { numbers[name] = parse(text); });
            Object.keys(LABELS).forEach((name) => {
                input[name].setCustomValidity("");
                input[name].classList.toggle("is-manual", name in manual);
                if (name in manual && document.activeElement !== input[name]) input[name].value = manual[name];
            });
            hidden("manualFields").value = JSON.stringify(manual);

            const invalid = Object.keys(numbers).filter((name) => !Number.isFinite(numbers[name]));
            if (!Number.isFinite(quantity)) invalid.push("quantity");
            const values = invalid.length ? null : solve(numbers, quantity, vatFactor);
            error.hidden = values !== null;
            if (values === null) {
                let culprits = invalid;
                if (!culprits.length) {
                    culprits = Object.keys(numbers).filter((name) => {
                        const others = {...numbers};
                        delete others[name];
                        return solve(others, quantity, vatFactor) !== null;
                    });
                    if (!culprits.length) culprits = Object.keys(numbers);
                }
                const names = culprits.map((name) => LABELS[name] || "Menge").join(", ");
                error.textContent = invalid.length
                    ? `Ungültige Zahl: ${names}`
                    : `Widerspruch zwischen manuellen Werten. Bitte eines dieser Felder leeren oder ändern: ${names}`;
                input[culprits[0]].setCustomValidity(error.textContent);
                return;
            }
            Object.keys(LABELS).forEach((name) => {
                if (!(name in manual) && document.activeElement !== input[name]) {
                    // Cent rounding can leave a discount a hair below zero; never show "-0.00".
                    const tiny = name.startsWith("discount") && values.discountEur < 0;
                    input[name].value = (tiny ? 0 : values[name] || 0).toFixed(2);
                }
            });
            // Unrounded, so that the server arrives at exactly the price shown here.
            hidden("discount").value = values.vkNet - values.netUnit;
        };

        Object.entries(input).forEach(([name, element]) => {
            // Select the whole value on focus so typing replaces it instead of appending.
            element.addEventListener("focus", () => element.select());
            element.addEventListener("blur", calculate);
            element.addEventListener("input", () => {
                if (name !== "quantity") {
                    if (element.value.trim()) manual[name] = element.value;
                    else delete manual[name];
                }
                calculate();
            });
        });
        // Loads stored prices and manual flags, e.g. when a standard position is chosen.
        root.addEventListener("cost-calc:load", (event) => {
            const {ekGross, vkGross, discountEur, manual: manualJson} = event.detail;
            Object.keys(manual).forEach((name) => delete manual[name]);
            Object.assign(manual, manualJson ? JSON.parse(manualJson) : {});
            input.ekGross.value = ekGross;
            input.vkGross.value = vkGross;
            input.discountEur.value = discountEur;
            if (!Object.keys(manual).length) adoptStoredPrices();
            calculate();
        });
        calculate();
    });
});
