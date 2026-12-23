(function () {
  const base = window.location.pathname.replace(/\/+$/, "");
  const titleEl = document.getElementById("deckTitle");
  const imageEl = document.getElementById("slideImage");
  const counterEl = document.getElementById("counter");
  const pdfLink = document.getElementById("pdfLink");
  const errorEl = document.getElementById("error");
  let slides = [];
  let current = 0;

  function showSlide(index) {
    if (!slides.length) return;
    current = Math.max(0, Math.min(slides.length - 1, index));
    imageEl.src = slides[current];
    counterEl.textContent = (current + 1) + " / " + slides.length;
    history.replaceState(null, "", "#" + (current + 1));
  }

  async function init() {
    try {
      const response = await fetch(base + "/meta");
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      slides = data.slides || [];
      if (!slides.length) throw new Error("No slide previews");
      titleEl.textContent = data.title || "Presentation";
      document.title = (data.title || "Presentation") + " — PDF slides";
      pdfLink.href = data.pdf_url || (base + "/deck.pdf");
      const hash = parseInt((window.location.hash || "").replace("#", ""), 10);
      showSlide(Number.isFinite(hash) && hash > 0 ? hash - 1 : 0);
    } catch (err) {
      errorEl.textContent = "Не удалось загрузить презентацию: " + err.message;
    }
  }

  document.getElementById("prevBtn").addEventListener("click", () => showSlide(current - 1));
  document.getElementById("nextBtn").addEventListener("click", () => showSlide(current + 1));
  document.getElementById("fullscreenBtn").addEventListener("click", () => {
    if (document.fullscreenElement) document.exitFullscreen();
    else document.documentElement.requestFullscreen().catch(() => {});
  });
  document.addEventListener("keydown", (event) => {
    if (["ArrowRight", "PageDown", " "].includes(event.key)) {
      event.preventDefault();
      showSlide(current + 1);
    } else if (["ArrowLeft", "PageUp"].includes(event.key)) {
      event.preventDefault();
      showSlide(current - 1);
    } else if (event.key === "Home") {
      showSlide(0);
    } else if (event.key === "End") {
      showSlide(slides.length - 1);
    } else if (event.key.toLowerCase() === "f") {
      document.getElementById("fullscreenBtn").click();
    }
  });
  imageEl.addEventListener("click", () => showSlide(current + 1));
  init();
})();
