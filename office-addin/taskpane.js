/* Office task pane: read the current selection, ask the local IDOS bridge and
   apply the answer through Office.js. Office.js is loaded by taskpane.html. */
(function () {
  "use strict";

  const token = document.querySelector('meta[name="idos-office-token"]')?.content || "";
  const OFFICE_SESSION_ID = (globalThis.crypto && crypto.randomUUID)
    ? crypto.randomUUID()
    : String(Date.now()) + "-" + Math.random().toString(16).slice(2);
  const $ = (id) => document.getElementById(id);
  const els = {
    host: $("host"), title: $("ctxTitle"), meta: $("ctxMeta"), preview: $("ctxPreview"),
    messages: $("messages"), prompt: $("prompt"), send: $("send"), refresh: $("refresh"),
    replace: $("replace"), insert: $("insert"), addSlide: $("addSlide"), status: $("status"),
  };
  let host = "Unknown";
  let context = { text: "", title: "", meta: "", kind: "Unknown" };
  let lastAnswer = "";
  const CM_TO_PT = 28.3464567;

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

  async function readWordHeaderFooters() {
    try {
      return await Word.run(async (ctx) => {
        const sections = ctx.document.sections;
        sections.load("items");
        await ctx.sync();
        const pairs = [];
        for (let i = 0; i < (sections.items || []).length; i += 1) {
          const section = sections.items[i];
          // Section.getHeader/getFooter return Word.Body directly.
          const header = section.getHeader("Primary");
          const footer = section.getFooter("Primary");
          header.load("text");
          footer.load("text");
          pairs.push({ section: i, header, footer });
        }
        await ctx.sync();
        return {
          headers: pairs.map((p) => ({ section: p.section, type: "Primary", text: p.header.text || "" })),
          footers: pairs.map((p) => ({ section: p.section, type: "Primary", text: p.footer.text || "" })),
        };
      });
    } catch (_) {
      // Older Word hosts may not expose Header.body; keep the document usable.
      return { headers: [], footers: [] };
    }
  }

  async function readWord() {
    const result = await Word.run(async (ctx) => {
      const selection = ctx.document.getSelection();
      selection.load("text,start,end");
      selection.font.load("name,size,bold,italic,underline,color,highlightColor,strikeThrough,superscript,subscript");
      const selectedParagraph = selection.paragraphs.getFirst();
      selectedParagraph.load("text,style,alignment,leftIndent,rightIndent,firstLineIndent,spaceBefore,spaceAfter,lineSpacing,outlineLevel");
      const body = ctx.document.body;
      body.paragraphs.load("items/text,items/style");
      body.tables.load("items/values,items/rowCount,items/styleBuiltIn,items/alignment,items/width");
      body.inlinePictures.load("items/altTextTitle,items/altTextDescription,items/width,items/height");
      ctx.document.sections.load("items");
      await ctx.sync();
      const paragraphs = (body.paragraphs.items || []).slice(0, 120).map((p, index) => ({
        index, text: clip(p.text || "", 800), style: p.style || "",
      }));
      const tables = (body.tables.items || []).slice(0, 20).map((t, index) => ({
        index, rows: t.rowCount || 0,
        cols: (t.values && t.values[0] && t.values[0].length) || 0,
        style: t.styleBuiltIn || "", alignment: t.alignment || "",
        values: (t.values || []).slice(0, 40).map((row) => row.map((cell) => clip(cell, 200))),
      }));
      const font = {};
      for (const key of ["name", "size", "bold", "italic", "underline", "color", "highlightColor",
        "strikeThrough", "superscript", "subscript"]) {
        try { font[key] = selection.font[key]; } catch (_) { /* unsupported property */ }
      }
      const paragraph = {
        index: paragraphs.findIndex((p) => p.text === selectedParagraph.text),
        text: selectedParagraph.text || "",
        style: selectedParagraph.style || "",
        alignment: selectedParagraph.alignment || "",
        leftIndent: selectedParagraph.leftIndent,
        rightIndent: selectedParagraph.rightIndent,
        firstLineIndent: selectedParagraph.firstLineIndent,
        spaceBefore: selectedParagraph.spaceBefore,
        spaceAfter: selectedParagraph.spaceAfter,
        lineSpacing: selectedParagraph.lineSpacing,
        outlineLevel: selectedParagraph.outlineLevel,
      };
      return {
        kind: "Word",
        title: "Word",
        meta: "Выделенный фрагмент",
        text: selection.text || "",
        data: {
          selection: { text: selection.text || "", start: selection.start, end: selection.end, font, paragraph },
          paragraphs, tables,
          images: (body.inlinePictures.items || []).map((img, index) => ({
            index, title: img.altTextTitle || "", alt: img.altTextDescription || "",
            width: img.width, height: img.height,
          })),
          sections: (ctx.document.sections.items || []).length,
        },
      };
    });
    try {
      result.data.headerFooters = await readWordHeaderFooters();
    } catch (_) {
      result.data.headerFooters = { headers: [], footers: [] };
    }
    return result;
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
        data: { address: range.address || "", values },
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
        data: { slides: texts },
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

  async function applyWord(mode, text = lastAnswer) {
    return Word.run(async (ctx) => {
      const selection = ctx.document.getSelection();
      selection.insertText(text, mode === "replace" ? Word.InsertLocation.replace : Word.InsertLocation.end);
      await ctx.sync();
    });
  }

  async function applyExcel(mode, text = lastAnswer) {
    return Excel.run(async (ctx) => {
      const selected = ctx.workbook.getSelectedRange();
      const cell = selected.getCell(0, 0);
      if (mode === "replace") {
        cell.values = [[text]];
      } else {
        const below = cell.getOffsetRange(1, 0);
        below.values = [[text]];
      }
      await ctx.sync();
    });
  }

  async function applyPowerPoint(text = lastAnswer) {
    return PowerPoint.run(async (ctx) => {
      const slides = ctx.presentation.getSelectedSlides();
      slides.load("items");
      await ctx.sync();
      const slide = (slides.items || [])[0] || ctx.presentation.slides.getItemAt(0);
      slide.shapes.addTextBox(text, 40, 80, 420, 180);
      await ctx.sync();
    });
  }

  async function wordTarget(ctx, target) {
    const text = String(target || "selection");
    if (text === "document") return ctx.document.body;
    if (text.startsWith("paragraph:")) {
      const paragraphs = ctx.document.body.paragraphs;
      paragraphs.load("items");
      await ctx.sync();
      const paragraph = (paragraphs.items || [])[Number(text.split(":")[1]) || 0];
      if (!paragraph) throw new Error("абзац не найден: " + text);
      return paragraph;
    }
    return ctx.document.getSelection();
  }

  async function wordTable(ctx, target) {
    const tables = ctx.document.body.tables;
    tables.load("items");
    await ctx.sync();
    const items = tables.items || [];
    if (String(target || "").includes("last")) {
      if (!items.length) throw new Error("в документе нет таблиц");
      return items[items.length - 1];
    }
    const match = String(target || "table:0").match(/\d+/);
    const index = match ? Number(match[0]) : 0;
    if (!items[index]) throw new Error(`таблица ${index} не найдена (всего ${items.length})`);
    return items[index];
  }

  function chartPng(type, labels, values, title) {
    const canvas = document.createElement("canvas");
    canvas.width = 900; canvas.height = 480;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff"; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = "#1f2937"; ctx.font = "bold 22px Segoe UI"; ctx.fillText(title || "Диаграмма", 40, 38);
    const max = Math.max(1, ...values.map((v) => Number(v) || 0));
    const colors = ["#7c8cff", "#39b980", "#ffb020", "#ff6b6b", "#38bdf8", "#a78bfa"];
    const left = 60, top = 70, width = 780, height = 340;
    if (type === "pie") {
      const total = values.reduce((sum, v) => sum + Math.max(0, Number(v) || 0), 0) || 1;
      let angle = -Math.PI / 2;
      values.forEach((value, index) => {
        const slice = (Math.max(0, Number(value) || 0) / total) * Math.PI * 2;
        ctx.beginPath(); ctx.moveTo(450, 250); ctx.arc(450, 250, 140, angle, angle + slice);
        ctx.closePath(); ctx.fillStyle = colors[index % colors.length]; ctx.fill(); angle += slice;
      });
    } else {
      const step = width / Math.max(1, values.length);
      values.forEach((value, index) => {
        const h = (Math.max(0, Number(value) || 0) / max) * height;
        ctx.fillStyle = colors[index % colors.length];
        ctx.fillRect(left + index * step + 12, top + height - h, Math.max(8, step - 24), h);
        ctx.fillStyle = "#374151"; ctx.font = "12px Segoe UI";
        ctx.fillText(String(labels[index] || ""), left + index * step + 8, top + height + 18);
      });
      ctx.strokeStyle = "#d1d5db"; ctx.beginPath(); ctx.moveTo(left, top + height); ctx.lineTo(left + width, top + height); ctx.stroke();
    }
    return canvas.toDataURL("image/png").split(",")[1];
  }

  function styleBuiltInName(value) {
    const low = String(value || "").trim().toLowerCase().replace(/\s+/g, " ");
    const aliases = {
      "заголовок 1": "Heading1", "заголовок1": "Heading1", "heading 1": "Heading1", "heading1": "Heading1",
      "заголовок 2": "Heading2", "заголовок2": "Heading2", "heading 2": "Heading2", "heading2": "Heading2",
      "заголовок 3": "Heading3", "заголовок3": "Heading3", "heading 3": "Heading3", "heading3": "Heading3",
      "обычный": "Normal", "normal": "Normal", "название": "Title", "title": "Title",
    };
    return aliases[low] || String(value || "").trim();
  }

  function tableStyleCandidates(value) {
    const raw = String(value || "").trim();
    const low = raw.toLowerCase().replace(/ё/g, "е");
    if (/grid\s*table\s*4.*accent\s*1|сетка таблицы 4.*акцент 1/.test(low)) {
      return ["GridTable4_Accent1", "GridTable4-Accent1", "Grid Table 4 - Accent 1", raw];
    }
    if (/table\s*grid|сетка таблицы|обычная сетка/.test(low)) {
      return ["TableGrid", "Table Grid", raw];
    }
    return [raw];
  }

  function applyTableStyle(table, value) {
    let last = null;
    for (const candidate of tableStyleCandidates(value)) {
      try {
        table.styleBuiltIn = candidate;
        return;
      } catch (err) {
        last = err;
      }
    }
    throw last || new Error("неизвестный стиль таблицы: " + value);
  }

  const W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";
  const PKG_NS = "http://schemas.microsoft.com/office/2006/xmlPackage";

  async function wrapOoxmlFragment(ctx, fragment) {
    fragment = String(fragment || "").replace(/^\s*<\?xml[^>]*\?>/i, "").trim();
    if (/^<w:r[\s>]/i.test(fragment)) fragment = "<w:p>" + fragment + "</w:p>";
    const packageResult = ctx.document.body.getRange().getOoxml();
    await ctx.sync();
    const packageXml = packageResult.value;
    if (!packageXml || !packageXml.includes("pkg:package")) {
      throw new Error("Word не вернул OOXML-пакет документа");
    }
    const parser = new DOMParser();
    const pkgDoc = parser.parseFromString(packageXml, "application/xml");
    const parts = Array.from(pkgDoc.getElementsByTagNameNS(PKG_NS, "part"));
    const part = parts.find((node) => node.getAttributeNS(PKG_NS, "name") === "/word/document.xml");
    if (!part) throw new Error("в OOXML-пакете нет word/document.xml");
    const xmlData = part.getElementsByTagNameNS(PKG_NS, "xmlData")[0];
    const docElement = xmlData && xmlData.firstElementChild;
    const body = docElement && docElement.getElementsByTagNameNS(W_NS, "body")[0];
    if (!body) throw new Error("в word/document.xml нет w:body");

    const fragmentDoc = parser.parseFromString(
      `<w:body xmlns:w="${W_NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">` +
      fragment + "</w:body>", "application/xml");
    if (fragmentDoc.getElementsByTagName("parsererror").length) {
      throw new Error("OOXML-фрагмент не является корректным XML");
    }
    const sectPr = body.lastElementChild && body.lastElementChild.localName === "sectPr"
      ? body.lastElementChild : null;
    // Replace the document body, do not append to the existing document:
    // otherwise insertOoxml receives a package containing the whole document.
    const newBody = body.cloneNode(false);
    for (const child of Array.from(fragmentDoc.documentElement.childNodes)) {
      newBody.appendChild(body.ownerDocument.importNode(child, true));
    }
    if (sectPr) newBody.appendChild(body.ownerDocument.importNode(sectPr, true));
    body.parentNode.replaceChild(newBody, body);
    return new XMLSerializer().serializeToString(pkgDoc);
  }

  async function applyOperation(operation) {
    const op = { ...(operation || {}) };
    const aliases = { style: "apply_style", insert: "insert_after", replace: "replace_selection",
      paragraph: "insert_paragraph" };
    if (aliases[op.op]) op.op = aliases[op.op];
    if (op.op === "replace_selection") {
      if (host === "Word") await applyWord("replace", op.text || "");
      else if (host === "Excel") await applyExcel("replace", op.text || "");
      else if (host === "PowerPoint") await applyPowerPoint(op.text || "");
      else throw new Error("неизвестный хост для replace_selection");
      return;
    }
    if (op.op === "insert_after") {
      if (host === "Word") await applyWord("insert", op.text || "");
      else if (host === "Excel") await applyExcel("insert", op.text || "");
      else throw new Error("insert_after поддержан в Word/Excel");
      return;
    }
    if (op.op === "set_cell") {
      if (host !== "Excel") throw new Error("set_cell доступен только в Excel");
      await Excel.run(async (ctx) => {
        const sheet = ctx.workbook.worksheets.getActiveWorksheet();
        sheet.getRange(op.cell).values = [[op.value ?? ""]];
        await ctx.sync();
      });
      return;
    }
    if (op.op === "add_slide_text") {
      if (host !== "PowerPoint") throw new Error("add_slide_text доступен только в PowerPoint");
      await applyPowerPoint(op.text || "");
      return;
    }
    if (host !== "Word") throw new Error("операция Word в другом хосте: " + op.op);
    if (op.op === "insert_paragraph") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const location = op.location === "Start" ? "Start" : "End";
        // insertParagraph at End is rejected by some Word hosts; inserting the
        // paragraph mark through insertText is consistent in Word 2016–365.
        target.insertText(String(op.text || "") + "\n", location);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "select") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const range = target.getRange ? target.getRange() : target;
        range.select();
        await ctx.sync();
      });
      return;
    }
    if (op.op === "delete_selection" || op.op === "clear") {
      await Word.run(async (ctx) => {
        const range = (await wordTarget(ctx, op.target));
        if (op.op === "clear") range.clear(); else range.delete();
        await ctx.sync();
      });
      return;
    }
    if (op.op === "format_text") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const range = target.getRange ? target.getRange() : target;
        const font = range.font;
        const attrs = op.attrs || {};
        if (attrs.name != null) font.name = attrs.name;
        if (attrs.size != null) font.size = Number(attrs.size);
        if (attrs.bold != null) font.bold = !!attrs.bold;
        if (attrs.italic != null) font.italic = !!attrs.italic;
        if (attrs.underline != null) font.underline = attrs.underline;
        if (attrs.color != null) font.color = attrs.color;
        if (attrs.strike != null) font.strikeThrough = !!attrs.strike;
        if (attrs.superscript != null) font.superscript = !!attrs.superscript;
        if (attrs.subscript != null) font.subscript = !!attrs.subscript;
        await ctx.sync();
      });
      return;
    }
    if (op.op === "format_paragraph") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const paragraph = target.paragraphs ? target.paragraphs.getFirst() : target;
        const attrs = op.attrs || {};
        for (const key of ["alignment", "leftIndent", "rightIndent", "firstLineIndent",
          "spaceBefore", "spaceAfter", "lineSpacing", "outlineLevel", "keepWithNext", "keepTogether",
          "pageBreakBefore", "widowControl"]) {
          if (attrs[key] != null) paragraph[key] = attrs[key];
        }
        await ctx.sync();
      });
      return;
    }
    if (op.op === "apply_style") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const paragraph = target.paragraphs ? target.paragraphs.getFirst() : target;
        paragraph.styleBuiltIn = styleBuiltInName(op.style);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "search_select") {
      await Word.run(async (ctx) => {
        let query = String(op.text || "");
        const options = { ...(op.options || {}) };
        const forms = !!(op.forms || options.forms);
        if (forms && query && !/[*?]/.test(query) && query.length > 3) {
          // «позиция» → «позици*», «позиц» → «позиц*»:
          // Word выделит слово целиком, а не основу.
          query = (query.length <= 5 ? query : query.slice(0, -2)) + "*";
          options.matchWildcards = true;
        }
        if (!options.matchWildcards) options.matchWholeWord = true;
        let results = ctx.document.body.search(query, options);
        results.load("items");
        await ctx.sync();
        let items = results.items || [];
        if (!items.length && query.length > 3 && !/[*?]/.test(query)) {
          results = ctx.document.body.search(query + "*",
            { ...options, matchWildcards: true });
          results.load("items");
          await ctx.sync();
          items = results.items || [];
        }
        let index = op.index;
        if (op.occurrence != null) index = Math.max(0, Number(op.occurrence) - 1);
        else if (index != null) {
          // The public word_text API uses 1-based occurrence numbers. Keep
          // index=0 for old callers, but index=2 means "second".
          index = Number(index) > 0 ? Number(index) - 1 : 0;
        } else if (options.occurrence != null) {
          index = Math.max(0, Number(options.occurrence) - 1);
        }
        const first = items[index || 0];
        if (!first) throw new Error("не найдено: " + query);
        first.select();
        await ctx.sync();
      });
      return;
    }
    if (op.op === "create_table") {
      await Word.run(async (ctx) => {
        const table = ctx.document.body.insertTable(Number(op.rows) || 2, Number(op.cols) || 2,
          "End", op.values || undefined);
        if (op.style) applyTableStyle(table, op.style);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "table_set_cell") {
      await Word.run(async (ctx) => {
        const table = (await wordTable(ctx, op.table));
        table.getCell(Number(op.row) || 0, Number(op.col) || 0).body.insertText(op.text || "", "Replace");
        await ctx.sync();
      });
      return;
    }
    if (op.op === "table_add_row") {
      await Word.run(async (ctx) => {
        (await wordTable(ctx, op.table)).addRows(op.location || "End", Number(op.count) || 1, op.values || undefined);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "table_add_column") {
      await Word.run(async (ctx) => {
        (await wordTable(ctx, op.table)).addColumns(op.location || "End", Number(op.count) || 1, op.values || undefined);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "table_merge") {
      await Word.run(async (ctx) => {
        (await wordTable(ctx, op.table)).mergeCells(Number(op.top) || 0, Number(op.left) || 0,
          Number(op.bottom) || 0, Number(op.right) || 0);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "table_format") {
      await Word.run(async (ctx) => {
        const table = (await wordTable(ctx, op.table));
        if (op.style) applyTableStyle(table, op.style);
        if (op.shading) table.shadingColor = op.shading;
        if (op.alignment) table.alignment = op.alignment;
        await ctx.sync();
      });
      return;
    }
    if (op.op === "delete_table") {
      await Word.run(async (ctx) => {
        (await wordTable(ctx, op.table)).delete();
        await ctx.sync();
      });
      return;
    }
    if (op.op === "insert_image") {
      await Word.run(async (ctx) => {
        const data = String(op.data || "").replace(/^data:[^;]+;base64,/, "");
        const target = await wordTarget(ctx, op.target);
        const picture = target.insertInlinePictureFromBase64(data, op.location || "End");
        if (op.width_cm) picture.width = Number(op.width_cm) * CM_TO_PT;
        if (op.height_cm) picture.height = Number(op.height_cm) * CM_TO_PT;
        if (op.width_cm || op.height_cm) picture.lockAspectRatio = !(op.width_cm && op.height_cm);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "insert_image_block") {
      await Word.run(async (ctx) => {
        const data = String(op.data || "").replace(/^data:[^;]+;base64,/, "");
        const body = ctx.document.body;
        const imageParagraph = body.insertParagraph("", "End");
        const range = imageParagraph.getRange ? imageParagraph.getRange() : imageParagraph;
        const picture = range.insertInlinePictureFromBase64(data, "End");
        if (op.width_cm) picture.width = Number(op.width_cm) * CM_TO_PT;
        if (op.height_cm) picture.height = Number(op.height_cm) * CM_TO_PT;
        if (op.width_cm || op.height_cm) picture.lockAspectRatio = !(op.width_cm && op.height_cm);
        if (op.caption) body.insertParagraph(String(op.caption), "End");
        await ctx.sync();
      });
      return;
    }
    if (op.op === "resize_image") {
      await Word.run(async (ctx) => {
        const pictures = ctx.document.body.inlinePictures;
        pictures.load("items");
        await ctx.sync();
        const picture = (pictures.items || [])[Number(op.index) || 0];
        if (!picture) throw new Error("изображение " + (op.index || 0) + " не найдено");
        if (op.width_cm) picture.width = Number(op.width_cm) * CM_TO_PT;
        if (op.height_cm) picture.height = Number(op.height_cm) * CM_TO_PT;
        if (op.width_cm || op.height_cm) picture.lockAspectRatio = !(op.width_cm && op.height_cm);
        await ctx.sync();
      });
      return;
    }
    if (op.op === "insert_chart") {
      const data = chartPng(op.type || "bar", op.labels || [], op.values || [], op.title || "");
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const picture = target.insertInlinePictureFromBase64(data, op.location || "End");
        if (op.width_cm) picture.width = Number(op.width_cm) * CM_TO_PT;
        if (op.height_cm) picture.height = Number(op.height_cm) * CM_TO_PT;
        await ctx.sync();
      });
      return;
    }
    if (op.op === "insert_textbox") {
      await Word.run(async (ctx) => {
        (await wordTarget(ctx, op.target)).insertTextBox(op.text || "", op.options || {});
        await ctx.sync();
      });
      return;
    }
    if (op.op === "insert_ooxml") {
      const raw = String(op.location || "End");
      const location = raw === "Start" ? "Before" : raw === "Replace" ? "After" : raw === "End" ? "After" : raw;
      await Word.run(async (ctx) => {
        const source = String(op.ooxml || "").trim();
        if (!source) throw new Error("нужен OOXML-пакет или фрагмент");
        const fullPackage = /<pkg:package[\s>]/i.test(source) ||
          /^<\?xml[\s\S]*<pkg:package[\s>]/i.test(source);
        if (!fullPackage && !/^<w:(p|tbl|r|sectPr)[\s>]/i.test(source)) {
          throw new Error("нужен полный pkg:package или WordprocessingML-фрагмент w:p/w:tbl");
        }
        const ooxml = fullPackage ? source : await wrapOoxmlFragment(ctx, source);
        const target = await wordTarget(ctx, op.target);
        target.insertOoxml(ooxml, location || "After");
        await ctx.sync();
      });
      return;
    }
    if (op.op === "page_break" || op.op === "section_break") {
      await Word.run(async (ctx) => {
        const target = await wordTarget(ctx, op.target);
        const range = target.getRange ? target.getRange() : target;
        if (op.op === "page_break") {
          // insertBreak("Page") throws GeneralException in some Word hosts,
          // especially when the target already ends with a page break.
          range.insertText("\f", "End");
        } else {
          range.insertBreak("SectionNext", "After");
        }
        await ctx.sync();
      });
      return;
    }
    if (op.op === "header_footer") {
      await Word.run(async (ctx) => {
        const section = ctx.document.sections.getFirst();
        const body = String(op.part || "header") === "footer"
          ? section.getFooter(op.type || "Primary") : section.getHeader(op.type || "Primary");
        body.clear();
        body.insertParagraph(op.text || "", "End");
        await ctx.sync();
      });
      return;
    }

    throw new Error("неизвестная операция: " + op.op);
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

  let pollStop = false;

  async function postOperationResult(op, ok, error, freshContext) {
    try {
      await fetch("/api/ops/result", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-IDOS-Office-Token": token },
        body: JSON.stringify({ id: op._id, ok, error: error || "", context: freshContext }),
      });
    } catch (_) { /* the bridge will time out and report the failure */ }
  }

  async function pollOperations() {
    while (!pollStop) {
      await new Promise((resolve) => setTimeout(resolve, 120));
      if (pollStop) break;
      try {
        const response = await fetch("/api/ops", { headers: { "X-IDOS-Office-Token": token } });
        if (response.status === 401) break;
        if (!response.ok) continue;
        const data = await response.json();
        for (const op of data.operations || []) {
          let ok = true, error = "";
          try {
            await applyOperation(op);
          } catch (err) {
            ok = false;
            error = String(err);
          }
          const fresh = await readContext();
          if (ok) context = fresh;
          await postOperationResult(op, ok, error, fresh);
        }
      } catch (_) { /* transient bridge/Office error */ }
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
    pollStop = false;
    const polling = pollOperations();
    try {
      const response = await fetch("/api/ask", {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-IDOS-Office-Token": token },
        body: JSON.stringify({ prompt, live: true, session_id: OFFICE_SESSION_ID,
          context: { ...context, text: clip(context.text, 12000) } }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(data.error || ("HTTP " + response.status));
      const answer = String(data.text || "").trim() || "Эйдос не вернул текст.";
      lastAnswer = answer;
      addMessage(answer, "assistant");
      const operations = Array.isArray(data.operations) ? data.operations : [];
      if (operations.length) {
        setStatus("Эйдос правит документ…");
        for (const operation of operations) await applyOperation(operation);
        setStatus("Готово: Эйдос изменил документ (" + operations.length + " операций).", "ok");
        lastAnswer = "";
        updateButtons();
        await refreshContext();
      } else {
        setStatus("Готово. Можно вставить ответ в документ.", "ok");
      }
      updateButtons();
    } catch (err) {
      addMessage("Ошибка: " + err, "sys");
      setStatus("Ошибка запроса: " + err, "err");
    } finally {
      pollStop = true;
      await polling;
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
