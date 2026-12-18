// Price calculator for positions.
//
// Every price field is either "manual" (typed by the user) or "auto" (derived from the others).
// Manual fields are never changed by the calculator. If manual fields contradict each other,
// the conflict is shown and nothing is changed until one of the involved fields is cleared.
// Clearing a field turns it back into an auto field.
(() => {
    const FIELD_LABELS = {
        quantity: "Menge",
        ekNet: "EK ohne MwSt",
        ekGross: "EK mit MwSt",
        markupEur: "Aufschlag (€)",
        markupPct: "Aufschlag (%)",
        vkNet: "VK ohne MwSt",
        vkGross: "VK mit MwSt",
        discountEur: "Rabatt (€)",
        discountPct: "Rabatt (%)",
        price: "Preis mit MwSt",
    };
    const FIELD_KEYS = Object.keys(FIELD_LABELS);
    // Auto fields that cannot be derived from manual ones keep their last value, in this order.
    // The last entry is the first one to give way to manual input.
    const STICKY_ORDER = ["ekNet", "discountEur", "vkNet"];

    const round2 = (value) => Math.round((value + Number.EPSILON) * 100) / 100;

    // Each equation links some fields. `solve` computes one field from the others (null if impossible),
    // `residual` and `tolerance` decide whether fully known fields are consistent (rounding to cents allowed).
    const buildEquations = (vat) => [
        {
            vars: ["ekGross", "ekNet"],
            solve: {
                ekGross: (v) => round2(v.ekNet * vat),
                ekNet: (v) => round2(v.ekGross / vat),
            },
            residual: (v) => v.ekGross - v.ekNet * vat,
            tolerance: () => 0.012,
        },
        {
            vars: ["vkGross", "vkNet"],
            solve: {
                vkGross: (v) => round2(v.vkNet * vat),
                vkNet: (v) => round2(v.vkGross / vat),
            },
            residual: (v) => v.vkGross - v.vkNet * vat,
            tolerance: () => 0.012,
        },
        {
            vars: ["markupEur", "vkNet", "ekNet"],
            solve: {
                markupEur: (v) => round2(v.vkNet - v.ekNet),
                vkNet: (v) => round2(v.ekNet + v.markupEur),
                ekNet: (v) => round2(v.vkNet - v.markupEur),
            },
            residual: (v) => v.markupEur - (v.vkNet - v.ekNet),
            tolerance: () => 0.015,
        },
        {
            vars: ["markupEur", "ekNet", "markupPct"],
            solve: {
                markupEur: (v) => round2(v.ekNet * v.markupPct / 100),
                markupPct: (v) => (v.ekNet === 0 ? null : v.markupEur / v.ekNet * 100),
                ekNet: (v) => (v.markupPct === 0 ? null : round2(v.markupEur * 100 / v.markupPct)),
            },
            residual: (v) => v.markupEur - v.ekNet * v.markupPct / 100,
            tolerance: (v) => 0.012 + Math.abs(v.ekNet) * 0.00005,
        },
        {
            vars: ["vkNet", "ekNet", "markupPct"],
            solve: {
                vkNet: (v) => round2(v.ekNet * (1 + v.markupPct / 100)),
                ekNet: (v) => (1 + v.markupPct / 100 === 0 ? null : round2(v.vkNet / (1 + v.markupPct / 100))),
                markupPct: (v) => (v.ekNet === 0 ? null : (v.vkNet / v.ekNet - 1) * 100),
            },
            residual: (v) => v.vkNet - v.ekNet * (1 + v.markupPct / 100),
            tolerance: (v) => 0.015 + Math.abs(v.ekNet) * 0.00005,
        },
        {
            vars: ["discountEur", "vkNet", "discountPct"],
            solve: {
                discountEur: (v) => round2(v.vkNet * v.discountPct / 100),
                discountPct: (v) => (v.vkNet === 0 ? null : v.discountEur / v.vkNet * 100),
                vkNet: (v) => (v.discountPct === 0 ? null : round2(v.discountEur * 100 / v.discountPct)),
            },
            residual: (v) => v.discountEur - v.vkNet * v.discountPct / 100,
            tolerance: (v) => 0.012 + Math.abs(v.vkNet) * 0.00005,
        },
        {
            vars: ["price", "quantity", "vkNet", "discountEur"],
            solve: {
                price: (v) => round2(v.quantity * (v.vkNet - v.discountEur) * vat),
                vkNet: (v) => (v.quantity === 0 ? null : round2(v.price / (v.quantity * vat) + v.discountEur)),
                discountEur: (v) => (v.quantity === 0 ? null : round2(v.vkNet - v.price / (v.quantity * vat))),
            },
            residual: (v) => v.price - v.quantity * (v.vkNet - v.discountEur) * vat,
            tolerance: (v) => 0.012 + 0.015 * Math.abs(v.quantity),
        },
        {
            vars: ["price", "quantity", "vkNet", "discountPct"],
            solve: {
                price: (v) => round2(v.quantity * v.vkNet * (1 - v.discountPct / 100) * vat),
                vkNet: (v) => {
                    const factor = v.quantity * (1 - v.discountPct / 100) * vat;
                    return factor === 0 ? null : round2(v.price / factor);
                },
                discountPct: (v) => {
                    const factor = v.quantity * v.vkNet * vat;
                    return factor === 0 ? null : (1 - v.price / factor) * 100;
                },
            },
            residual: (v) => v.price - v.quantity * v.vkNet * (1 - v.discountPct / 100) * vat,
            tolerance: (v) => 0.012 + 0.015 * Math.abs(v.quantity) + Math.abs(v.quantity * v.vkNet) * 0.00005,
        },
    ];

    // Computes all field values from the manual ones.
    // `manual` maps field name to number; `soft` holds the last values of auto fields.
    // Returns {values, conflicts}; each conflict lists the manual fields that contradict each other.
    const solveFields = (vat, manual, soft) => {
        const equations = buildEquations(vat);
        const known = new Map();
        Object.entries(manual).forEach(([key, value]) => {
            known.set(key, {value, support: new Set([key])});
        });
        // The quantity is never derived; without manual input it keeps its last value.
        if (!known.has("quantity")) {
            known.set("quantity", {value: soft.quantity ?? 1, support: new Set()});
        }

        const currentValues = () => {
            const values = {};
            known.forEach((entry, key) => { values[key] = entry.value; });
            return values;
        };
        const propagate = () => {
            let hasChanged = true;
            while (hasChanged) {
                hasChanged = false;
                equations.forEach((equation) => {
                    const unknown = equation.vars.filter((key) => !known.has(key));
                    if (unknown.length !== 1) return;
                    const solver = equation.solve[unknown[0]];
                    if (!solver) return;
                    const value = solver(currentValues());
                    if (value === null || !Number.isFinite(value)) return;
                    const support = new Set();
                    equation.vars
                        .filter((key) => key !== unknown[0])
                        .forEach((key) => known.get(key).support.forEach((item) => support.add(item)));
                    known.set(unknown[0], {value, support});
                    hasChanged = true;
                });
            }
        };

        propagate();

        const conflicts = [];
        const seenConflicts = new Set();
        equations.forEach((equation) => {
            if (!equation.vars.every((key) => known.has(key))) return;
            const values = currentValues();
            if (Math.abs(equation.residual(values)) <= equation.tolerance(values)) return;
            const fields = new Set();
            equation.vars.forEach((key) => known.get(key).support.forEach((item) => fields.add(item)));
            const id = [...fields].sort().join(",");
            if (fields.size && !seenConflicts.has(id)) {
                seenConflicts.add(id);
                conflicts.push({fields: [...fields]});
            }
        });

        // Auto fields that are still open keep their previous value and drive the rest.
        STICKY_ORDER.forEach((key) => {
            if (!known.has(key)) {
                known.set(key, {value: soft[key] ?? 0, support: new Set()});
                propagate();
            }
        });

        const values = {};
        FIELD_KEYS.forEach((key) => {
            values[key] = known.has(key) ? known.get(key).value : (soft[key] ?? 0);
        });
        return {values, conflicts};
    };

    const parseManual = (text) => {
        let data;
        try {
            data = JSON.parse(text || "{}");
        } catch (error) {
            return {};
        }
        const manual = {};
        FIELD_KEYS.forEach((key) => {
            if (data && Number.isFinite(data[key])) manual[key] = data[key];
        });
        return manual;
    };

    const parseNumber = (text) => parseFloat(String(text).replace(",", "."));

    const formatValue = (key, value) => (
        key === "quantity" ? String(Math.round(value * 1000) / 1000) : value.toFixed(2)
    );

    window.costSolver = {solveFields, FIELD_KEYS};

    document.addEventListener("DOMContentLoaded", () => {
        document.querySelectorAll("[data-cost-calc]").forEach((root) => {
            const vat = 1 + parseFloat(root.dataset.vat) / 100;
            const input = {};
            root.querySelectorAll("[data-field]").forEach((element) => {
                input[element.dataset.field] = element;
            });
            const manualStore = root.querySelector("[name=manualFields]");
            const conflictBox = root.querySelector("[data-conflict]");
            const state = {manual: {}, soft: {}, conflicts: []};

            const readStored = (key) => {
                const value = parseNumber(input[key].value);
                return Number.isNaN(value) ? 0 : value;
            };
            const setSoftFromStored = (ekGross, vkGross, discountEur) => {
                state.soft.ekNet = round2(ekGross / vat);
                state.soft.vkNet = round2(vkGross / vat);
                state.soft.discountEur = discountEur;
            };

            const showConflicts = () => {
                const conflictFields = new Set();
                state.conflicts.forEach((conflict) => conflict.fields.forEach((key) => conflictFields.add(key)));
                Object.entries(input).forEach(([key, element]) => {
                    element.classList.toggle("is-conflict", conflictFields.has(key));
                });
                if (!conflictBox) return;
                conflictBox.hidden = state.conflicts.length === 0;
                conflictBox.textContent = state.conflicts.map((conflict) => (
                    "Widerspruch: " + conflict.fields.map((key) => FIELD_LABELS[key]).join(", ")
                    + " passen nicht zusammen."
                )).join(" ") + (state.conflicts.length
                    ? " Die Werte bleiben unverändert. Lösche eines dieser Felder, damit es sich wieder automatisch berechnet."
                    : "");
            };

            // Recomputes all fields; the field being typed in keeps its text.
            const recalculate = (editedKey) => {
                const result = solveFields(vat, state.manual, state.soft);
                state.soft = result.values;
                state.conflicts = result.conflicts;
                Object.entries(input).forEach(([key, element]) => {
                    if (key !== editedKey) element.value = formatValue(key, result.values[key]);
                    element.classList.toggle("is-auto", !(key in state.manual));
                });
                if (manualStore) manualStore.value = JSON.stringify(state.manual);
                showConflicts();
            };

            Object.entries(input).forEach(([key, element]) => {
                if (element.type === "hidden") return;
                element.addEventListener("focus", () => element.select());
                element.addEventListener("input", () => {
                    if (element.value.trim() === "") {
                        delete state.manual[key];
                    } else {
                        const value = parseNumber(element.value);
                        if (Number.isNaN(value)) return;
                        state.manual[key] = value;
                    }
                    recalculate(key);
                });
                element.addEventListener("blur", () => recalculate(null));
            });

            // Loads stored values and manual flags, e.g. when a standard position is chosen.
            root.addEventListener("cost-calc:load", (event) => {
                const {ekGross, vkGross, discountEur, manual} = event.detail;
                const quantity = state.manual.quantity;
                state.manual = parseManual(manual);
                delete state.manual.quantity;
                if (quantity !== undefined) state.manual.quantity = quantity;
                setSoftFromStored(parseNumber(ekGross) || 0, parseNumber(vkGross) || 0, parseNumber(discountEur) || 0);
                recalculate(null);
            });

            const form = root.closest("form");
            if (form) {
                form.addEventListener("submit", (event) => {
                    recalculate(null);
                    if (state.conflicts.length) {
                        event.preventDefault();
                        if (conflictBox) conflictBox.scrollIntoView({block: "center"});
                    }
                });
            }

            // Initial state: stored gross values plus the saved manual flags.
            state.manual = parseManual(manualStore ? manualStore.value : "");
            state.soft.quantity = input.quantity ? readStored("quantity") || 1 : 1;
            setSoftFromStored(readStored("ekGross"), readStored("vkGross"), readStored("discountEur"));
            recalculate(null);
        });
    });
})();
