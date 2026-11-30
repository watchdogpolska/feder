// Fedrowanie fundraiser pop-up (markup: feder/main/templates/fundraiser_popup.html).
// Shows after a few seconds or after scrolling part of the page. Once closed
// (or the CTA is clicked) it stays hidden for 7 days, and it never shows after
// the end of 2026. The server-side show_fundraiser_popup tag also stops
// rendering it then.
(function () {
  var CONFIG = {
    link: "https://zrzutka.pl/z/fedrowanie",
    raised: null, // e.g. 8450 - shows a progress bar; null = no bar
    goal: 20000,
    delayMs: 8000, // show after this many ms...
    scrollFraction: 0.4, // ...or after scrolling 40% of the page
    hideForDays: 7, // after closing, don't show again for this many days
    end: "2027-01-01T00:00:00+01:00", // never show from this moment on
  };

  var KEY = "wdfp-zamkniety";
  var el = document.getElementById("wdfp");
  if (!el || Date.now() >= new Date(CONFIG.end).getTime()) return;
  try {
    var closedAt = Number(localStorage.getItem(KEY) || 0);
    if (closedAt && Date.now() - closedAt < CONFIG.hideForDays * 864e5) return;
  } catch (e) {}

  el.querySelector("[data-wdfp-cta]").href = CONFIG.link;
  if (typeof CONFIG.raised === "number") {
    var pct = Math.max(
      0,
      Math.min(100, Math.round((CONFIG.raised / CONFIG.goal) * 100)),
    );
    var fmt = function (n) {
      return n.toLocaleString("pl-PL") + " zł";
    };
    el.querySelector("[data-wdfp-fill]").style.width = pct + "%";
    el.querySelector("[data-wdfp-barlabel]").textContent =
      "Zebraliśmy " + fmt(CONFIG.raised) + " z " + fmt(CONFIG.goal) + ".";
    el.querySelector("[data-wdfp-bar]").hidden = false;
  }

  var shown = false,
    lastFocus = null;
  function open() {
    if (shown) return;
    shown = true;
    lastFocus = document.activeElement;
    el.classList.add("wdfp--open");
    window.removeEventListener("scroll", onScroll);
  }
  function remember() {
    try {
      localStorage.setItem(KEY, String(Date.now()));
    } catch (e) {}
  }
  function close() {
    el.classList.remove("wdfp--open");
    remember();
    if (lastFocus && lastFocus.focus && el.contains(document.activeElement))
      lastFocus.focus();
  }
  function onScroll() {
    var h = document.documentElement.scrollHeight - window.innerHeight;
    if (h > 0 && window.scrollY / h >= CONFIG.scrollFraction) open();
  }

  el.querySelectorAll("[data-wdfp-close]").forEach(function (b) {
    b.addEventListener("click", close);
  });
  el.querySelector("[data-wdfp-cta]").addEventListener("click", remember);
  el.addEventListener("keydown", function (e) {
    if (e.key === "Escape") close();
  });
  window.addEventListener("scroll", onScroll, { passive: true });
  setTimeout(open, CONFIG.delayMs);
})();
