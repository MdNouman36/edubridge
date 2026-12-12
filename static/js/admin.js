document.addEventListener("DOMContentLoaded", () => {
  const sidebar = document.getElementById("admin-sidebar");
  const toggle = document.querySelector("[data-admin-toggle]");
  const backdrop = document.querySelector("[data-admin-close]");
  const setOpen = (open) => {
    sidebar?.classList.toggle("ap-sidebar-open", open);
    backdrop?.classList.toggle("ap-backdrop-open", open);
    toggle?.setAttribute("aria-expanded", String(open));
    toggle?.setAttribute("aria-label", open ? "Close admin navigation" : "Open admin navigation");
    document.body.classList.toggle("ap-nav-open", open);
  };
  toggle?.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    setOpen(open);
    if (open) sidebar?.querySelector("a")?.focus();
  });
  backdrop?.addEventListener("click", () => {
    setOpen(false);
    toggle?.focus();
  });
  sidebar?.querySelectorAll(".ap-nav a").forEach((link) => link.addEventListener("click", () => setOpen(false)));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && toggle?.getAttribute("aria-expanded") === "true") {
      setOpen(false);
      toggle.focus();
    }
  });
  document.querySelectorAll(".ap-flash-close").forEach((button) => {
    button.addEventListener("click", () => button.closest(".ap-flash")?.remove());
  });
  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm || "Are you sure?")) event.preventDefault();
    });
  });
});
