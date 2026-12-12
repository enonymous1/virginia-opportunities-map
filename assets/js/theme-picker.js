/* Theme picker: Light / Dark / Auto mode on the fixed Slate
 * palette (chosen 2026-12-12; the five-palette picker was
 * removed at the owner's pick).
 *
 * The stored localStorage value is the MODE (light/dark/auto),
 * never the resolved theme, so Auto keeps following the OS. A
 * missing or invalid stored value falls back to Auto. The old
 * stored palette key is removed on load (and in each page's
 * inline pre-paint script), so a returning visitor who picked
 * another palette lands on Slate. The pre-paint script applies
 * the initial mode/theme before first paint; this file wires up
 * the dropdown and live OS changes.
 *
 * The pure helpers are exported for Node tests when available.
 */
(function () {
  "use strict";

  var DEFAULT_MODE = "auto";
  var STORAGE_KEY = "virginia-opportunities-map-theme-mode";
  /* Legacy key from the removed palette picker: deleted, never read. */
  var LEGACY_PALETTE_STORAGE_KEY =
    "virginia-opportunities-map-theme-palette";
  var MODES = ["light", "dark", "auto"];
  var LABELS = { light: "Light", dark: "Dark", auto: "Auto" };

  function normalizeThemeMode(value) {
    return MODES.indexOf(value) !== -1 ? value : DEFAULT_MODE;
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
      STORAGE_KEY: STORAGE_KEY,
      LEGACY_PALETTE_STORAGE_KEY: LEGACY_PALETTE_STORAGE_KEY,
      MODES: MODES,
      normalizeThemeMode: normalizeThemeMode,
      resolveThemeMode: resolveThemeMode
    };
  }

  if (typeof document === "undefined") {
    return;
  }

  var media = window.matchMedia("(prefers-color-scheme: dark)");

  function storedMode() {
    try {
      return window.localStorage.getItem(STORAGE_KEY);
    } catch (e) {
      return null;
    }
  }

  function dropLegacyPalette() {
    try {
      window.localStorage.removeItem(LEGACY_PALETTE_STORAGE_KEY);
    } catch (e) { /* storage unavailable: nothing stored to drop */ }
  }

  function applyTheme(mode) {
    var normalized = normalizeThemeMode(mode);
    document.documentElement.setAttribute("data-theme-mode", normalized);
    document.documentElement.setAttribute(
      "data-theme", resolveThemeMode(normalized, media.matches));
    document.querySelectorAll("[data-theme-picker]").forEach(function (picker) {
      var button = picker.querySelector("[data-theme-picker-button]");
      if (button) {
        button.setAttribute("aria-label", "Theme: " + LABELS[normalized]);
      }
      picker.querySelectorAll("[data-theme-option]").forEach(function (item) {
        item.setAttribute(
          "aria-checked",
          item.getAttribute("data-theme-option") === normalized ? "true" : "false");
      });
    });
    return normalized;
  }

  function pickMode(mode) {
    var applied = applyTheme(mode);
    try {
      window.localStorage.setItem(STORAGE_KEY, applied);
    } catch (e) { /* storage unavailable: mode applies for this page only */ }
  }

  // Auto follows the OS live; an explicit Light/Dark pick does not.
  function onMediaChange() {
    if (document.documentElement.getAttribute("data-theme-mode") === "auto") {
      applyTheme("auto");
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
      menu.querySelectorAll("[data-theme-option]"));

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
        pickMode(item.getAttribute("data-theme-option"));
        closeMenu(true);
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

  dropLegacyPalette();
  applyTheme(normalizeThemeMode(storedMode()));
})();
