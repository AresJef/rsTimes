window.addEventListener("load", () => {
    for (const button of document.querySelectorAll("button.copybtn")) {
        button.setAttribute("aria-label", "Copy code");
    }
});

window.addEventListener("DOMContentLoaded", () => {
    const field = document.querySelector("main [data-filter-input]");
    if (!field) return;
    const rows = document.querySelectorAll("main [data-filter-row]");
    function applyFilter() {
        const term = field.value.trim().toLowerCase();
        for (const row of rows) {
            row.hidden = !row.textContent.toLowerCase().includes(term);
        }
    }
    field.addEventListener("input", applyFilter);
    applyFilter();
});
