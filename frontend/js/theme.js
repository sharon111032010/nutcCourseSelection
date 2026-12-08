// Run before stylesheets so the stored or system theme is applied before first paint.
(() => {
  const key = "nutc-ui-theme";
  const media = window.matchMedia("(prefers-color-scheme: dark)");
  const valid = (value) => value === "light" || value === "dark";
  let choice = "system";
  try {
    const stored = localStorage.getItem(key);
    if (valid(stored)) choice = stored;
  } catch {
    // Storage may be unavailable; the theme still works for this page.
  }

  function apply() {
    document.documentElement.dataset.theme = choice === "system" ?
      (media.matches ? "dark" : "light") : choice;
    document.querySelectorAll("[data-theme-choice]").forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.themeChoice === choice));
    });
  }

  apply();
  document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll("[data-theme-choice]").forEach((button) => {
      button.addEventListener("click", () => {
        choice = button.dataset.themeChoice;
        try {
          if (choice === "system") localStorage.removeItem(key);
          else localStorage.setItem(key, choice);
        } catch {
          // Keep the user's choice in memory when storage is unavailable.
        }
        apply();
      });
    });
    apply();
  });
  media.addEventListener("change", () => {
    if (choice === "system") apply();
  });
  window.addEventListener("storage", (event) => {
    if (event.key !== key && event.key !== null) return;
    choice = valid(event.newValue) ? event.newValue : "system";
    apply();
  });
})();
