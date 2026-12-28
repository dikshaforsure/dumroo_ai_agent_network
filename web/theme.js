// The light or dark theme. Loaded before the styles, so a page never flashes in the wrong one.
"use strict";

{
  const root = document.documentElement;
  const system = matchMedia("(prefers-color-scheme: dark)");
  const THEMES = ["light", "dark"];
  const read = () => { try { return localStorage.getItem("theme"); } catch { return null; } };  // A browser can forbid storage.
  let chosen = read();  // Kept here too, so the button also works without storage.
  const icon = (name) => `/static/icons.svg#${name}`;
  let button;

  /** What the person chose, or else what their computer uses. */
  function apply() {
    const dark = THEMES.includes(chosen) ? chosen === "dark" : system.matches;
    root.dataset.theme = dark ? "dark" : "light";
    document.querySelector("meta[name=theme-color]")?.setAttribute("content", dark ? "#0f1430" : "#ffffff");
    if (!button) return;
    const label = dark ? "Use the light theme" : "Use the dark theme";
    button.setAttribute("aria-label", label);
    button.title = label;
    button.querySelector("use").setAttribute("href", icon(dark ? "sun" : "moon"));
  }

  function change() {
    chosen = (THEMES.includes(chosen) ? chosen : root.dataset.theme) === "dark" ? "light" : "dark";
    try { localStorage.setItem("theme", chosen); } catch { /* Then it lasts for this page only. */ }
    if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches) document.startViewTransition(apply);
    else apply();
  }

  apply();
  system.addEventListener("change", apply);
  addEventListener("storage", () => { chosen = read(); apply(); });  // Changed in another tab.
  document.addEventListener("DOMContentLoaded", () => {
    button = document.getElementById("theme");
    button?.addEventListener("click", change);
    apply();
  });
}
