"use strict";
const review = {
  target: null,
  results: null,

  clearTarget() {
    this.target = null;
    $("review-note").value = "";
  },
  clearDocument() {
    this.results = null;
    $("query").value = "";
    this.clearTarget();
  },
  pageLoaded(info) {
    this.clearTarget();
    if (this.results?.revision !== info.revision) this.results = null;
  },
  dirty() {
    return state.mode === "review" && $("review-note").value !== (this.target?.note || "");
  },
  pick(target, focus = false) {
    this.target = target;
    $("review-note").value = target?.note || "";
    renderObjects();
    renderInspector();
    if (focus) $("review-note").focus();
  },
  pickText(obj) {
    this.pick({ action: "highlight", id: obj.id, label: obj.text, box: obj.display_bbox });
  },
  pickPoint(x, y) {
    this.pick({ action: "sticky", x, y, label: "新便签", box: [x, y, x + 10, y + 10] }, true);
  },
  drawBox(layer) {
    const place = (node, rect) => {
      const [x0, y0, x1, y1] = rect;
      const { width, height } = state.pageData;
      node.style.left = `${100 * x0 / width}%`;
      node.style.top = `${100 * y0 / height}%`;
      node.style.width = `${100 * (x1 - x0) / width}%`;
      node.style.height = `${100 * (y1 - y0) / height}%`;
      layer.append(node);
    };
    for (const mark of state.pageData.marks || []) {
      const button = document.createElement("button");
      button.className = "mark-hit";
      button.title = mark.note || (mark.kind === "sticky" ? "查看便签" : "查看高亮");
      button.setAttribute("aria-label", button.title);
      button.addEventListener("click", event => {
        event.stopPropagation();
        if (leaveForm()) this.pickMark(mark);
      });
      place(button, mark.box);
    }
    if (this.target) {
      const box = document.createElement("span");
      box.className = "review-box";
      place(box, this.target.box);
    }
  },
  pickMark(mark) {
    this.pick({ ...mark, action: "update", label: mark.kind === "sticky" ? "便签" : "高亮" });
  },
  controls() {
    const r = this.results;
    $("review-note").disabled = state.busy || !this.target;
    $("prev-hit").disabled = state.busy || !r || r.index < 1;
    $("next-hit").disabled = state.busy || !r || (r.index + 1 >= r.hits.length && !r.next);
    $("save-mark").disabled = state.busy || !this.target ||
      (this.target.kind === "sticky" || this.target.action === "sticky") && !$("review-note").value.trim();
  },
  panel() {
    const r = this.results;
    const target = this.target;
    $("search-nav").hidden = !r;
    if (r) $("search-status").textContent = r.hits.length
      ? `${r.index + 1} / ${r.hits.length}${r.next ? "+" : ""} 处 · 第 ${r.hits[r.index].page + 1} 页`
      : "未找到匹配的文字";
    $("review-target").textContent = target ? target.label : "点文字以高亮，点空白处贴便签。";
    $("save-mark").textContent = { highlight: "保存高亮", sticky: "添加便签", update: "更新批注" }[target?.action] || "保存批注";
    $("delete-mark").hidden = target?.action !== "update";
    const list = $("marks-list");
    list.replaceChildren();
    const marks = state.pageData.marks || [];
    if (!marks.length) {
      const empty = document.createElement("p");
      empty.className = "field-note";
      empty.textContent = "本页暂无批注";
      list.append(empty);
    }
    for (const mark of marks) {
      const button = document.createElement("button");
      const name = mark.kind === "sticky" ? "便签" : "高亮";
      button.className = "mark-row";
      button.textContent = mark.note ? `${name} · ${mark.note}` : name;
      button.setAttribute("aria-pressed", String(target?.xref === mark.xref));
      button.addEventListener("click", () => {
        if (leaveForm()) this.pickMark(mark);
      });
      list.append(button);
    }
  },
  async showHit(index) {
    const r = this.results;
    const hit = r.hits[index];
    if (hit.page !== state.page) await loadPage(hit.page);
    if (this.results !== r) return;
    r.index = index;
    this.pick({ action: "highlight", query: r.query, ordinal: hit.ordinal, label: r.query, box: hit.box });
    document.querySelector(".review-box")?.scrollIntoView({ block: "nearest", inline: "nearest" });
  },
  async search(query) {
    const result = await api("/api/search", { query, revision: state.info.revision });
    this.results = { ...result, query, index: 0, revision: state.info.revision };
    if (result.hits.length) await this.showHit(0);
    else this.pick(null);
  },
  async step(delta) {
    const r = this.results;
    const index = r.index + delta;
    if (index === r.hits.length && r.next) {
      const more = await api("/api/search", { query: r.query, revision: r.revision, ...r.next });
      r.hits.push(...more.hits);
      r.next = more.next;
    }
    if (r.hits[index]) await this.showHit(index);
  },
  async save(remove = false) {
    const target = this.target;
    if (!target) return;
    const payload = { action: remove ? "remove" : target.action, page: state.page, revision: state.info.revision,
      note: $("review-note").value, id: target.id, query: target.query, ordinal: target.ordinal,
      xref: target.xref, x: target.x, y: target.y };
    const result = await api("/api/annotation", payload);
    await showPageChange(result, remove ? "已删除批注，可撤销" : "已保存批注，导出 PDF 后可查看", [result.page]);
  },
  init() {
    $("search-form").addEventListener("submit", event => {
      event.preventDefault();
      const query = $("query").value.trim();
      if (query && leaveForm()) busy(() => this.search(query));
    });
    for (const [id, delta] of [["prev-hit", -1], ["next-hit", 1]]) {
      $(id).addEventListener("click", () => { if (leaveForm()) busy(() => this.step(delta)); });
    }
    $("review-note").addEventListener("input", () => { this.controls(); updateDocumentState(); });
    $("save-mark").addEventListener("click", () => busy(() => this.save()));
    $("delete-mark").addEventListener("click", () => { if (leaveForm()) busy(() => this.save(true)); });
    $("sticky-top").addEventListener("click", () => {
      if (leaveForm()) this.pickPoint(Math.min(22, state.pageData.width / 4), Math.min(22, state.pageData.height / 4));
    });
    $("number-pages").addEventListener("click", () => {
      $("number-error").hidden = true;
      $("number-form").reset();
      $("number-panel").showModal();
    });
    $("number-close").addEventListener("click", () => $("number-panel").close());
    $("number-panel").addEventListener("cancel", e => { if (state.busy) e.preventDefault(); });
    $("number-form").addEventListener("submit", e => {
      e.preventDefault();
      busy(async () => {
        try {
          const result = await api("/api/number-pages", { revision: state.info.revision,
            range: $("number-range").value.trim() || "all", start: Number($("number-start").value),
            position: $("number-position").value });
          $("number-panel").close();
          await showPageChange(result, `已为 ${result.numbered} 页添加页码，可撤销`);
        } catch (error) {
          $("number-error").textContent = error.message;
          $("number-error").hidden = false;
        }
      });
    });
  }
};
