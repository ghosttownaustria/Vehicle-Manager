// Fills the position form of an order from a selected standard position.
// The stored values and manual flags are handed to the price calculator (cost_markup.js).
document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-standard-position-picker]").forEach((picker) => {
        const form = picker.closest("form");

        picker.addEventListener("change", () => {
            const option = picker.selectedOptions[0];
            if (!option || !option.value) return;

            form.querySelector("[name=description]").value = option.dataset.description;
            form.querySelector("[data-cost-calc]").dispatchEvent(new CustomEvent("cost-calc:load", {
                detail: {
                    ekGross: option.dataset.amount,
                    vkGross: option.dataset.saleAmount,
                    discountEur: option.dataset.discount,
                    manual: option.dataset.manual,
                },
            }));
            form.querySelector("[data-field=quantity]").focus();
        });
    });
});
