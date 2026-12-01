"use strict";
(() => {
  const root = document.documentElement;
  const preference = window.matchMedia("(prefers-color-scheme: dark)");
  const key = "studio-appearance";
  let choice;
  try { choice = localStorage.getItem(key); } catch {}
  function paint() {
    const theme = ["light", "dark"].includes(choice) ? choice : preference.matches ? "dark" : "light";
    root.dataset.theme = theme;
    const dark = theme === "dark";
    document.querySelector('link[rel="icon"]').href = `brand/huoye-symbol-${dark ? "white" : "black"}.svg`;
    const toggle = document.getElementById("theme-toggle");
    if (toggle) {
      toggle.setAttribute("aria-pressed", String(dark));
      toggle.title = dark ? "切换到浅色背景" : "切换到深色背景";
    }
  }
  paint();
  preference.addEventListener("change", paint);
  window.addEventListener("storage", event => {
    if (event.key === key || event.key === null) { choice = event.newValue; paint(); }
  });
  document.addEventListener("DOMContentLoaded", () => {
    paint();
    document.getElementById("theme-toggle").addEventListener("click", () => {
      choice = root.dataset.theme === "dark" ? "light" : "dark";
      try { localStorage.setItem(key, choice); } catch {}
      paint();
    });
  });
})();
