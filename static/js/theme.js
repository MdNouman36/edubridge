(() => {
  const storageKey = "edubridge-theme";
  const choices = new Set(["light", "dark", "system"]);
  const legacyChoices = new Map([
    ["sand", "light"],
    ["forest", "light"],
    ["neon-light", "light"],
    ["neon-dark", "dark"],
  ]);
  const root = document.documentElement;
  let selected = "system";
  let colorSchemePreference = null;

  try {
    colorSchemePreference = window.matchMedia("(prefers-color-scheme: dark)");
  } catch (_error) {
    colorSchemePreference = null;
  }

  try {
    const stored = window.localStorage.getItem(storageKey);
    if (choices.has(stored)) {
      selected = stored;
    } else if (legacyChoices.has(stored)) {
      selected = legacyChoices.get(stored);
      window.localStorage.setItem(storageKey, selected);
    }
  } catch (_error) {
    // The active theme still works for this page when storage is unavailable.
  }

  const resolvedTheme = () => {
    if (selected !== "system") return selected;
    return colorSchemePreference?.matches ? "dark" : "light";
  };

  const applyTheme = () => {
    const resolved = resolvedTheme();
    root.dataset.themeChoice = selected;
    root.dataset.theme = resolved;
    root.dataset.bsTheme = resolved;
    root.style.colorScheme = resolved === "dark" ? "dark" : "light";

    const themeColor = document.querySelector('meta[name="theme-color"]');
    if (themeColor) {
      const colors = {
        light: "#f7f8fa",
        dark: "#0d0f14",
      };
      themeColor.setAttribute("content", colors[resolved]);
    }
  };

  const bindControls = () => {
    document.querySelectorAll("[data-theme-select]").forEach((control) => {
      control.value = selected;
      control.addEventListener("change", () => {
        const choice = control.value;
        if (!choices.has(choice)) return;
        selected = choice;
        try {
          window.localStorage.setItem(storageKey, selected);
        } catch (_error) {
          // Keep the selection for this page even if local storage is blocked.
        }
        applyTheme();
        document.querySelectorAll("[data-theme-select]").forEach((item) => {
          item.value = selected;
        });
      });
    });
  };

  applyTheme();
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", bindControls, { once: true });
  } else {
    bindControls();
  }

  if (colorSchemePreference) {
    const handleSystemChange = () => {
      if (selected === "system") applyTheme();
    };
    if (typeof colorSchemePreference.addEventListener === "function") {
      colorSchemePreference.addEventListener("change", handleSystemChange);
    } else if (typeof colorSchemePreference.addListener === "function") {
      colorSchemePreference.addListener(handleSystemChange);
    }
  }
})();
