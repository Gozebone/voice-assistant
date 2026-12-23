(function () {
  const keyInput = document.getElementById("apiKey");
  const statusEl = document.getElementById("status");
  const decksEl = document.getElementById("decks");
  const createError = document.getElementById("createError");
  let token = localStorage.getItem("presentationKey") || "";
  keyInput.value = token;

  async function api(path, options = {}) {
    const response = await fetch(path, {
      ...options,
      headers: {
        "Content-Type": "application/json",
        "Authorization": "Bearer " + token,
        ...(options.headers || {}),
      },
    });
    const text = await response.text();
    let data = {};
    try { data = text ? JSON.parse(text) : {}; } catch (_) { data = { raw: text }; }
    if (!response.ok) throw new Error(data.error || data.message || ("HTTP " + response.status));
    return data;
  }

  function el(tag, attrs = {}, text = "") {
    const node = document.createElement(tag);
    Object.assign(node, attrs);
    if (text) node.textContent = text;
    return node;
  }

  function renderDecks(decks) {
    decksEl.innerHTML = "";
    if (!decks.length) {
      decksEl.appendChild(el("p", { className: "note" }, "Презентаций пока нет."));
      return;
    }
    for (const deck of decks) {
      const card = el("div", { className: "card" });
      card.appendChild(el("h2", {}, deck.title || "Без названия"));
      if (deck.subtitle) card.appendChild(el("div", { className: "meta" }, deck.subtitle));
      card.appendChild(el("div", { className: "meta" },
        `${deck.page_count} слайдов · ${deck.theme} · ${deck.language} · ${(deck.created_at || "").slice(0, 16).replace("T", " ")}`));
      if ((deck.warnings || []).length) {
        card.appendChild(el("div", { className: "meta" }, deck.warnings.join(" · ")));
      }
      const actions = el("div", { className: "actions" });
      const openLink = el("a", { href: deck.preview_url, target: "_blank", rel: "noopener" });
      openLink.appendChild(el("button", { className: "primary", type: "button" }, "Открыть слайды"));
      actions.appendChild(openLink);
      const pdfLink = el("a", { href: deck.pdf_url, target: "_blank", rel: "noopener" });
      pdfLink.appendChild(el("button", { type: "button" }, "PDF"));
      actions.appendChild(pdfLink);
      const recompile = el("button", { type: "button" }, "Пересобрать");
      recompile.addEventListener("click", async () => {
        try { await api(`/api/decks/${deck.deck_id}/compile`, { method: "POST", body: "{}" }); await load(); }
        catch (err) { statusEl.textContent = "Ошибка: " + err.message; }
      });
      actions.appendChild(recompile);
      const remove = el("button", { className: "danger", type: "button" }, "Удалить");
      remove.addEventListener("click", async () => {
        if (!confirm("Удалить презентацию?")) return;
        try { await api(`/api/decks/${deck.deck_id}`, { method: "DELETE" }); await load(); }
        catch (err) { statusEl.textContent = "Ошибка: " + err.message; }
      });
      actions.appendChild(remove);
      card.appendChild(actions);
      decksEl.appendChild(card);
    }
  }

  async function load() {
    if (!token) {
      statusEl.textContent = "Введите API key, чтобы увидеть презентации.";
      return;
    }
    statusEl.textContent = "Загрузка…";
    try {
      const data = await api("/api/decks");
      statusEl.textContent = "Подключено. Презентаций: " + (data.decks || []).length;
      renderDecks(data.decks || []);
    } catch (err) {
      statusEl.textContent = "Ошибка: " + err.message;
    }
  }

  document.getElementById("saveKey").addEventListener("click", () => {
    token = keyInput.value.trim();
    localStorage.setItem("presentationKey", token);
    load();
  });
  keyInput.addEventListener("keydown", (event) => {
    if (event.key === "Enter") document.getElementById("saveKey").click();
  });
  document.getElementById("refresh").addEventListener("click", load);
  document.getElementById("createBtn").addEventListener("click", async () => {
    createError.textContent = "";
    try {
      const title = document.getElementById("newTitle").value.trim();
      const markdown = document.getElementById("newOutline").value;
      const theme = document.getElementById("newTheme").value;
      const language = document.getElementById("newLanguage").value;
      const deck = await api("/api/decks/from-outline", {
        method: "POST",
        body: JSON.stringify({ markdown, title, theme, language }),
      });
      await load();
      if (deck.preview_url) window.open(deck.preview_url, "_blank", "noopener");
    } catch (err) {
      createError.textContent = err.message;
    }
  });
  load();
})();
