/* Theme picker: Light / Dark / Auto mode plus five color palettes.
 *
 * The stored localStorage values are the MODE (light/dark/auto) and
 * the PALETTE name, never the resolved theme, so Auto keeps
 * following the OS. Missing or invalid stored values fall back to
 * the project defaults below (Auto mode, Forest palette; a
 * visitor's stored choice still wins). The inline
 * pre-paint script in each page's <head> applies the initial
 * mode/theme/palette before first paint; this file wires up the
 * dropdown and live OS changes.
 *
 * The pure helpers are exported for Node tests when available.
 */
(function () {
  "use strict";

  var DEFAULT_MODE = "auto";
  var DEFAULT_PALETTE = "forest";
  var STORAGE_KEY = "virginia-opportunities-map-theme-mode";
  var PALETTE_STORAGE_KEY = "virginia-opportunities-map-theme-palette";
  var MODES = ["light", "dark", "auto"];
  var PALETTES = ["slate", "ocean", "forest", "ember", "plum"];
  var LABELS = { light: "Light", dark: "Dark", auto: "Auto" };
  var PALETTE_LABELS = {
    slate: "Slate", ocean: "Ocean", forest: "Forest",
    ember: "Ember", plum: "Plum"
  };

  function normalizeThemeMode(value) {
    return MODES.indexOf(value) !== -1 ? value : DEFAULT_MODE;
  }

  function normalizePalette(value) {
    return PALETTES.indexOf(value) !== -1 ? value : DEFAULT_PALETTE;
  }

  function resolveThemeMode(mode, prefersDark) {
    var normalized = normalizeThemeMode(mode);
    if (normalized === "auto") {
      return prefersDark ? "dark" : "light";
    }
    return normalized;
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      DEFAULT_MODE: DEFAULT_MODE,
      DEFAULT_PALETTE: DEFAULT_PALETTE,
      STORAGE_KEY: STORAGE_KEY,
      PALETTE_STORAGE_KEY: PALETTE_STORAGE_KEY,
      MODES: MODES,
      PALETTES: PALETTES,
      normalizeThemeMode: normalizeThemeMode,
      normalizePalette: normalizePalette,
      resolveThemeMode: resolveThemeMode
    };
  }

  if (typeof document === "undefined") {
    return;
  }

  var media = window.matchMedia("(prefers-color-scheme: dark)");

  function storedValue(key) {
    try {
      return window.localStorage.getItem(key);
    } catch (e) {
      return null;
    }
  }

  function currentMode() {
    return normalizeThemeMode(
      document.documentElement.getAttribute("data-theme-mode"));
  }

  function currentPalette() {
    return normalizePalette(
      document.documentElement.getAttribute("data-palette"));
  }

  function applyTheme(mode, palette) {
    var normalized = normalizeThemeMode(mode);
    var normalizedPalette = normalizePalette(palette);
    document.documentElement.setAttribute("data-theme-mode", normalized);
    document.documentElement.setAttribute(
      "data-theme", resolveThemeMode(normalized, media.matches));
    document.documentElement.setAttribute("data-palette", normalizedPalette);
    document.querySelectorAll("[data-theme-picker]").forEach(function (picker) {
      var button = picker.querySelector("[data-theme-picker-button]");
      if (button) {
        button.setAttribute(
          "aria-label",
          "Theme: " + LABELS[normalized] + ", " +
            PALETTE_LABELS[normalizedPalette] + " palette");
      }
      picker.querySelectorAll("[data-theme-option]").forEach(function (item) {
        item.setAttribute(
          "aria-checked",
          item.getAttribute("data-theme-option") === normalized ? "true" : "false");
      });
      picker.querySelectorAll("[data-palette-option]").forEach(function (item) {
        item.setAttribute(
          "aria-checked",
          item.getAttribute("data-palette-option") === normalizedPalette
            ? "true" : "false");
      });
    });
    return { mode: normalized, palette: normalizedPalette };
  }

  function pickMode(mode) {
    var applied = applyTheme(mode, currentPalette());
    try {
      window.localStorage.setItem(STORAGE_KEY, applied.mode);
    } catch (e) { /* storage unavailable: mode applies for this page only */ }
  }

  function pickPalette(palette) {
    var applied = applyTheme(currentMode(), palette);
    try {
      window.localStorage.setItem(PALETTE_STORAGE_KEY, applied.palette);
    } catch (e) { /* storage unavailable: palette applies for this page only */ }
  }

  // Auto follows the OS live; an explicit Light/Dark pick does not.
  function onMediaChange() {
    if (document.documentElement.getAttribute("data-theme-mode") === "auto") {
      applyTheme("auto", currentPalette());
    }
  }
  if (typeof media.addEventListener === "function") {
    media.addEventListener("change", onMediaChange);
  } else if (typeof media.addListener === "function") {
    media.addListener(onMediaChange);
  }

  document.querySelectorAll("[data-theme-picker]").forEach(function (picker) {
    var button = picker.querySelector("[data-theme-picker-button]");
    var menu = picker.querySelector("[data-theme-picker-menu]");
    if (!button || !menu) {
      return;
    }
    var items = Array.prototype.slice.call(
      menu.querySelectorAll("[data-theme-option], [data-palette-option]"));

    function isOpen() {
      return !menu.hidden;
    }

    function openMenu(focusChecked) {
      menu.hidden = false;
      button.setAttribute("aria-expanded", "true");
      var target = items.filter(function (item) {
        return item.getAttribute("aria-checked") === "true";
      })[0] || items[0];
      if (focusChecked && target) {
        target.focus();
      }
    }

    function closeMenu(refocus) {
      menu.hidden = true;
      button.setAttribute("aria-expanded", "false");
      if (refocus) {
        button.focus();
      }
    }

    button.addEventListener("click", function () {
      if (isOpen()) {
        closeMenu(false);
      } else {
        openMenu(false);
      }
    });

    button.addEventListener("keydown", function (event) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        openMenu(true);
      } else if (event.key === "Escape" && isOpen()) {
        closeMenu(false);
      }
    });

    items.forEach(function (item, index) {
      item.addEventListener("click", function () {
        if (item.hasAttribute("data-palette-option")) {
          // Palette picks keep the menu open so palettes can be
          // previewed one after another; Escape/outside-click closes.
          pickPalette(item.getAttribute("data-palette-option"));
        } else {
          pickMode(item.getAttribute("data-theme-option"));
          closeMenu(true);
        }
      });
      item.addEventListener("keydown", function (event) {
        var next = null;
        if (event.key === "ArrowDown") {
          next = items[(index + 1) % items.length];
        } else if (event.key === "ArrowUp") {
          next = items[(index - 1 + items.length) % items.length];
        } else if (event.key === "Home") {
          next = items[0];
        } else if (event.key === "End") {
          next = items[items.length - 1];
        } else if (event.key === "Escape") {
          event.preventDefault();
          closeMenu(true);
          return;
        } else if (event.key === "Tab") {
          closeMenu(false);
          return;
        }
        if (next) {
          event.preventDefault();
          next.focus();
        }
      });
    });

    document.addEventListener("click", function (event) {
      if (isOpen() && !picker.contains(event.target)) {
        closeMenu(false);
      }
    });
  });

  applyTheme(
    normalizeThemeMode(storedValue(STORAGE_KEY)),
    normalizePalette(storedValue(PALETTE_STORAGE_KEY)));
})();
