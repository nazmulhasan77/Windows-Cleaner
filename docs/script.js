/* Windows Cleaner — landing page interactions. */
(function () {
  "use strict";

  var REPO = "nazmulhasan77/Windows-Cleaner";

  /* Sticky nav shadow ------------------------------------------------- */
  var nav = document.getElementById("nav");
  function onScroll() {
    if (nav) nav.classList.toggle("is-stuck", window.scrollY > 8);
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();

  /* Reveal on scroll -------------------------------------------------- */
  var revealables = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window) {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        entry.target.classList.add("is-visible");
        observer.unobserve(entry.target);
      });
    }, { rootMargin: "0px 0px -60px 0px", threshold: 0.08 });
    revealables.forEach(function (el) { observer.observe(el); });
  } else {
    revealables.forEach(function (el) { el.classList.add("is-visible"); });
  }

  /* Copy-to-clipboard -------------------------------------------------- */
  document.querySelectorAll(".copy").forEach(function (button) {
    button.addEventListener("click", function () {
      var text = button.getAttribute("data-copy") || "";
      var done = function () {
        var original = button.textContent;
        button.textContent = "Copied";
        button.classList.add("is-done");
        window.setTimeout(function () {
          button.textContent = original;
          button.classList.remove("is-done");
        }, 1400);
      };
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(done, function () {});
      } else {
        var area = document.createElement("textarea");
        area.value = text;
        document.body.appendChild(area);
        area.select();
        try { document.execCommand("copy"); done(); } catch (e) { /* ignore */ }
        document.body.removeChild(area);
      }
    });
  });

  /* Latest release metadata -------------------------------------------- */
  var versionText = document.getElementById("version-text");
  var heroMeta = document.getElementById("hero-meta");

  fetch("https://api.github.com/repos/" + REPO + "/releases/latest", {
    headers: { Accept: "application/vnd.github+json" }
  })
    .then(function (response) {
      if (!response.ok) throw new Error("release lookup failed");
      return response.json();
    })
    .then(function (release) {
      if (versionText && release.tag_name) {
        versionText.textContent = release.tag_name;
      }
      var zip = (release.assets || []).filter(function (asset) {
        return asset.name === "Windows-Cleaner.zip";
      })[0];
      if (heroMeta && zip) {
        var mb = (zip.size / (1024 * 1024)).toFixed(1);
        heroMeta.textContent =
          mb + " MB download  ·  Windows 10 / 11  ·  Portable .zip, no installer  ·  GUI + PowerShell CLI";
      }
    })
    .catch(function () {
      /* Offline or rate limited — the static copy stays as-is. */
    });
})();
