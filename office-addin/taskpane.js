/* Office task pane: read the current selection, ask the local IDOS bridge and
   apply the answer through Office.js. Office.js is loaded by taskpane.html. */
(function () {
  "use strict";

  const token = document.querySelector('meta[name="idos-office-token"]')?.content || "";
  const $ = (id) => document.getElementById(id);
  const els = {
    host: $("host"), title: $("ctxTitle"), meta: $("ctxMeta"), preview: $("ctxPreview"),
    messages: $("messages"), prompt: $("prompt"), send: $("send"), refresh: $("refresh"),
    replace: $("replace"), insert: $("insert"), addSlide: $("addSlide"), status: $("status"),
  };
  let host = "Unknown";
  let context = { text: "", title: "", meta: "", kind: "Unknown" };
  let lastAnswer = "";

  function esc(value) {
    return String(value ?? "");
  }

  function setStatus(text, kind) {
    els.status.textContent = text || "";
    els.status.className = "status" + (kind ? " " + kind : "");
  }

  function addMessage(text, kind) {
    const node = document.createElement("div");
    node.className = "msg " + kind;
    node.textContent = text;
    els.messages.appendChild(node);
    els.messages.scrollTop = els.messages.scrollHeight;
  }

  function clip(value, limit) {
    const text = String(value ?? "");
    return text.length > limit ? text.slice(0, limit) + "\n…" : text;
  }

  async function readWord() {
    return Word.run(async (ctx) => {
      const selection = ctx.document.getSelection();
      selection.load("text");
      await ctx.sync();
      return {
        kind: "Word",
        title: "Word",
        meta: "Выделенный фрагмент",
        text: selection.text || "",
      };
    });
  }

  async function readExcel() {
    return Excel.run(async (ctx) => {
      const range = ctx.workbook.getSelectedRange();
      range.load("address,values");
      await ctx.sync();
      const values = range.values || [];
      return {
        kind: "Excel",
        title: "Excel",
        meta: range.address || "Выделенный диапазон",
        text: values.map((row) => row.map((cell) => String(cell ?? "")).join("\t")).join("\n"),
      };
    });
  }

  async function readPowerPoint() {
    return PowerPoint.run(async (ctx) => {
      const slides = ctx.presentation.getSelectedSlides();
      slides.load("items");
      await ctx.sync();
      const texts = [];
      for (const slide of slides.items || []) {
        slide.shapes.load("items");
      }
      await ctx.sync();
      for (const slide of slides.items || []) {
        for (const shape of slide.shapes.items || []) {
          try {
            const text = shape.textFrame.textRange.text;
            if (text) texts.push(text);
          } catch (_) { /* shape without text */ }
        }
      }
      return {
        kind: "PowerPoint",
        title: "PowerPoint",
        meta: (slides.items || []).length ? "Выбранный слайд" : "Слайды не выбраны",
        text: texts.join("\n\n"),
      };
    });
  }

  async function readContext() {
    try {
      if (host === "Word") return await readWord();
      if (host === "Excel") return await readExcel();
      if (host === "PowerPoint") return await readPowerPoint();
    } catch (err) {
      return { kind: host, title: host, meta: "Не удалось прочитать выделение", text: String(err) };
    }
    return { kind: host, title: host, meta: "Неизвестный хост Office", text: "" };
  }

  async function refreshContext() {
    context = await readContext();
    els.title.textContent = context.title || "Документ";
    els.meta.textContent = context.meta || "";
    els.preview.textContent = clip(context.text, 1800) || "(выделение пустое)";
    els.host.textContent = host;
    updateButtons();
  }

  function updateButtons() {
    const ready = !!lastAnswer && host !== "Unknown";
    els.replace.disabled = !ready || host === "PowerPoint";
    els.insert.disabled = !ready || host === "PowerPoint";
    els.addSlide.disabled = !ready || host !== "PowerPoint";
  }

  async function applyWord(mode) {
    return Word.run(async (ctx) => {
      const selection = ctx.document.getSelection();
      selection.insertText(lastAnswer, mode === "replace" ? Word.InsertLocation.replace : Word.InsertLocation.end);
      await ctx.sync();
    });
  }

  async function applyExcel(mode) {
    return Excel.run(async (ctx) => {
      const selected = ctx.workbook.getSelectedRange();
      const cell = selected.getCell(0, 0);
      if (mode === "replace") {
        cell.values = [[lastAnswer]];
      } else {
        const below = cell.getOffsetRange(1, 0);
        below.values = [[lastAnswer]];
      }
      await ctx.sync();
    });
  }

  async function applyPowerPoint() {
    return PowerPoint.run(async (ctx) => {
      const slides = ctx.presentation.getSelectedSlides();
      slides.load("items");
      await ctx.sync();
      const slide = (slides.items || [])[0] || ctx.presentation.slides.getItemAt(0);
      slide.shapes.addTextBox(lastAnswer, 40, 80, 420, 180);
      await ctx.sync();
    });
  }

  async function apply(mode) {
    if (!lastAnswer) return;
    setStatus("Вставляю ответ…");
    try {
      if (host === "Word") await applyWord(mode);
      else if (host === "Excel") await applyExcel(mode);
      else if (host === "PowerPoint") await applyPowerPoint();
      else throw new Error("Этот хост Office пока не поддержан");
      setStatus("Готово: ответ вставлен в документ", "ok");
      await refreshContext();
    } catch (err) {
      setStatus("Не удалось изменить документ: " + err, "err");
    }
  }

  async function send() {
    const prompt = els.prompt.value.trim();
    if (!prompt) return;
    if (!token) {
      setStatus("Нет токена моста. Запустите Setup-OfficeAddin.ps1 и перезагрузите панель.", "err");
      return;
    }
    els.send.disabled = true;
    els.prompt.disabled = true;
    addMessage(prompt, "user");
    els.prompt.value = "";
    setStatus("Эйдос думает…");
    await refreshContext();
    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-IDOS-Office-Token": token },
        body: JSON.stringify({ prompt, context: { ...context, text: clip(context.text, 12000) } }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
      const answer = String(data.text || "").trim() || "Эйдос не вернул текст.";
      lastAnswer = answer;
      addMessage(answer, "assistant");
      setStatus("Готово. Можно вставить ответ в документ.", "ok");
      updateButtons();
    } catch (err) {
      addMessage("Ошибка: " + err, "sys");
      setStatus("Ошибка запроса: " + err, "err");
    } finally {
      els.send.disabled = false;
      els.prompt.disabled = false;
      els.prompt.focus();
    }
  }

  els.send.addEventListener("click", send);
  els.prompt.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) send();
  });
  els.refresh.addEventListener("click", refreshContext);
  els.replace.addEventListener("click", () => apply("replace"));
  els.insert.addEventListener("click", () => apply("insert"));
  els.addSlide.addEventListener("click", () => apply("slide"));

  Office.onReady((info) => {
    host = String(info.host || "Unknown");
    els.host.textContent = host;
    setStatus("Подключено к " + host);
    refreshContext();
  }).catch((err) => {
    setStatus("Office.js не загрузился: " + err, "err");
  });
})();
