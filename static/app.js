"use strict";
const $ = (id) => document.getElementById(id);
const state = { doc: null, info: null, page: 0, pageData: null, selected: null, mode: "text", add: null, busy: false, exported: 0, baseline: null };
let toastTimer;
let upgradeUrl;
let online = !["127.0.0.1", "localhost", ""].includes(location.hostname);
let maxUploadMB = online ? 20 : 100;
const previewCache = new Map();
let previewScope;

function toast(message, error = false) {
  clearTimeout(toastTimer);
  $("toast").textContent = message;
  $("toast").classList.toggle("error", error);
  $("toast").hidden = false;
  toastTimer = setTimeout(() => { $("toast").hidden = true; }, error ? 7000 : 4500);
}

function endpoint(path, params = {}) {
  const query = new URLSearchParams({ ...(state.doc ? { doc: state.doc } : {}), ...params });
  return path + (query.size ? "?" + query : "");
}

async function api(path, body, params = {}, raw = false) {
  let response;
  try {
    response = await fetch(endpoint(path, params), {
      method: body === undefined ? "GET" : "POST",
      headers: body === undefined ? {} : { "X-Editor-Request": "1", "Content-Type": raw ? "application/octet-stream" : "application/json" },
      body: body === undefined ? undefined : raw ? body : JSON.stringify(body),
    });
  } catch {
    throw new Error(online ? "工作室连接中断，请检查网络后重试。" : "本机服务未连接，请重新双击「启动工具.command」。");
  }
  if (!response.ok) throw await responseError(response);
  return response.json();
}

async function responseError(response) {
  try {
    const data = await response.json();
    if (data.error) return new Error(data.error);
  } catch { /* The reverse proxy returns HTML for upload limits and outages. */ }
  const messages = {
    413: `请选择 ${maxUploadMB} MB 以内的文件。`,
    429: "请求过于频繁，请稍后再试。",
    502: "服务暂时不可用，请稍后重试。",
    503: "工作室暂时繁忙，请稍后重试。",
    504: "处理超时，请稍后重试或改用本机版。",
  };
  return new Error(messages[response.status] || "处理失败，请重试。");
}

function validPdfUpload(file) {
  if (file.size > maxUploadMB * 1024 ** 2) {
    toast(`请选择 ${maxUploadMB} MB 以内的 PDF。`, true);
    return false;
  }
  if (!file.name.toLowerCase().endsWith(".pdf")) {
    toast("请选择 PDF 文件。", true);
    return false;
  }
  return true;
}

function controls() {
  document.body.classList.toggle("busy", state.busy);
  $("workspace").setAttribute("aria-busy", String(state.busy));
  document.querySelectorAll("button:not(#theme-toggle),select,input,textarea").forEach((el) => { el.disabled = state.busy; });
  review.controls();
  document.querySelectorAll("[data-mode]").forEach(button => { button.disabled = state.busy || !state.pageData; });
  $("undo").disabled = state.busy || !state.info?.can_undo;
  $("redo").disabled = state.busy || !state.info?.can_redo;
  $("export").disabled = state.busy || !state.doc;
  $("prev-page").disabled = state.busy || !state.pageData || state.page === 0;
  $("next-page").disabled = state.busy || !state.pageData || state.page + 1 >= (state.info?.page_count ?? 0);
  $("page-jump").disabled = state.busy || !state.pageData;
  document.querySelector('[data-page-action="delete"]').disabled = state.busy || (state.info?.page_count ?? 0) < 2;
  document.querySelector('[data-page-action="earlier"]').disabled = state.busy || state.page === 0;
  document.querySelector('[data-page-action="later"]').disabled = state.busy || state.page + 1 >= (state.info?.page_count ?? 0);
  $("choose").setAttribute("aria-busy", String(state.busy));
  $("apply").textContent = state.busy ? "处理中…" : state.mode === "add" ? "添加到页面" : "应用修改";
  updateDocumentState();
}

async function busy(work, message = "正在处理，请稍候…") {
  if (state.busy) return;
  state.busy = true;
  controls();
  const feedback = setTimeout(() => {
    $("work-message").textContent = message;
    $("work-feedback").hidden = false;
  }, 350);
  let errorTarget;
  try { await work(); }
  catch (error) {
    if (!$("text-form").hidden) {
      $("form-error").textContent = error.message;
      $("form-error").hidden = false;
      errorTarget = $("form-error");
    }
    toast(error.message, true);
  } finally {
    clearTimeout(feedback);
    $("work-feedback").hidden = true;
    state.busy = false;
    controls();
    errorTarget?.focus();
  }
}

function formValue() {
  return JSON.stringify([$("text-content").value, $("font-size").value, $("text-color").value, $("font").value]);
}

function textDirty() {
  return !!(state.baseline && !$("text-form").hidden && formValue() !== state.baseline);
}

function updateDocumentState() {
  const text = textDirty();
  const note = review.dirty();
  const unsaved = state.info && state.info.snapshot !== state.exported;
  const status = text || note ? "待应用" : unsaved ? "未导出" : state.info?.snapshot ? "已导出" : "原始文档";
  if ($("document-state").textContent !== status) $("document-state").textContent = status;
  $("document-state").dataset.pending = String(text || note || !!unsaved);
  $("export").textContent = text ? "应用并导出 PDF" : note ? "保存并导出 PDF" : "导出 PDF";
  $("convert").textContent = text || note ? "应用并转换" : "转换与导出";
}

async function applyDraft() {
  if (textDirty()) await applyTextChange();
  else if (review.dirty()) await review.save();
}

function leaveForm() {
  if (review.dirty()) return confirm("批注尚未保存，放弃这次输入并继续？");
  if (textDirty()) {
    return confirm("这段文字的修改还没有应用。放弃输入并继续？");
  }
  return true;
}

function leaveDocument() {
  if (!leaveForm()) return false;
  if (state.info && state.info.snapshot !== state.exported) {
    return confirm("当前修改还没有导出。关闭后本次修改会丢失，是否继续？");
  }
  return true;
}

async function openDocument(file, demo = false, intent = "text") {
  if (state.busy || !leaveDocument()) return;
  if (file && !validPdfUpload(file)) return;
  let opened = false;
  await busy(async () => {
    const previous = state.info;
    const previousId = state.doc;
    // Open independently: only retire the previous document after the new
    // preview and its editable objects are ready together.
    const info = demo ? await api("/api/demo", {}, { doc: "" }) : await api("/api/open", file, { doc: "", name: file.name }, true);
    let view;
    try {
      view = await readPage(info.doc_id, 0);
    } catch (error) {
      await api("/api/close", { revision: info.revision }, { doc: info.doc_id }).catch(() => {});
      throw error;
    }
    await showDocument(info, 0, info.snapshot, intent === "word" ? "text" : intent, view);
    if (previous && !document.body.classList.contains("legacy-service")) {
      await api("/api/close", { revision: previous.revision }, { doc: previousId }).catch(() => {});
    }
    opened = true;
  }, "正在打开 PDF 并加载第一页…");
  if (opened && intent === "word") openConvert("all");
}

async function showDocument(info, page = 0, exported = info.snapshot, mode = "text", view = null) {
  review.clearDocument();
  state.doc = info.doc_id;
  state.pageData = null;
  state.info = info;
  state.page = 0;
  state.selected = null;
  state.baseline = null;
  state.exported = exported;
  state.mode = mode;
  document.body.classList.add("editing");
  $("open").hidden = $("file-info").hidden = false;
  $("welcome").hidden = true;
  $("workspace").hidden = false;
  $("export").hidden = $("convert").hidden = false;
  $("file-name").textContent = `${info.name} · ${info.page_count} 页`;
  $("file-name").title = info.name;
  $("edit-status").textContent = "已打开文档";
  buildPages();
  updateModes();
  const index = Number.isInteger(page) ? Math.max(0, Math.min(page, info.page_count - 1)) : 0;
  if (view) displayPage(index, view);
  else await loadPage(index);
}

function rememberDocument() {
  try {
    sessionStorage.setItem("pdf-session", JSON.stringify({ doc: state.doc, page: state.page, exported: state.exported }));
  } catch { /* The editor also works with browser storage disabled. */ }
}

function buildPages(changedPages = null) {
  const pages = $("pages");
  if (pages.dataset.doc === state.doc && pages.children.length === state.info.page_count) {
    for (const button of pages.children) {
      const page = Number(button.dataset.page);
      if (changedPages && !changedPages.includes(page)) continue;
      const src = endpoint("/api/preview", { page, thumb: 1, v: state.info.revision });
      const image = button.querySelector("img");
      if (image.getAttribute("src") !== src) image.src = src;
    }
    return;
  }
  const list = document.createDocumentFragment();
  for (let page = 0; page < state.info.page_count; page++) {
    const button = document.createElement("button");
    button.className = "page-thumb";
    button.dataset.page = page;
    button.setAttribute("aria-label", `第 ${page + 1} 页`);
    const img = new Image();
    img.alt = "";
    img.loading = "lazy";
    img.decoding = "async";
    img.src = endpoint("/api/preview", { page, thumb: 1, v: state.info.revision });
    const label = document.createElement("span");
    label.textContent = page + 1;
    button.append(img, label);
    button.addEventListener("click", () => {
      navigatePage(page);
    });
    list.append(button);
  }
  pages.replaceChildren(list);
  pages.dataset.doc = state.doc;
}

async function readPage(doc, page) {
  const info = await api("/api/page", undefined, { doc, page });
  const scope = `${doc}:${info.revision}`;
  if (previewScope !== scope) { previewCache.clear(); previewScope = scope; }
  if (previewCache.has(page)) return { info, image: previewCache.get(page) };
  const image = new Image();
  image.src = endpoint("/api/preview", { doc, page, v: info.revision });
  try { await image.decode(); }
  catch { throw new Error(`第 ${page + 1} 页的预览未加载，请重试。`); }
  previewCache.set(page, image);
  if (previewCache.size > 3) previewCache.delete(previewCache.keys().next().value);
  return { info, image };
}

async function navigatePage(page) {
  if (state.busy || !state.info) return;
  if (!Number.isInteger(page) || page < 0 || page >= state.info.page_count) {
    $("page-jump").value = state.page + 1;
    return toast(`请输入 1 至 ${state.info.page_count} 之间的页码。`, true);
  }
  if ((page === state.page && state.pageData) || !leaveForm()) {
    $("page-jump").value = state.page + 1;
    return;
  }
  await busy(() => loadPage(page), `正在加载第 ${page + 1} 页…`);
  $("page-jump").value = state.page + 1;
}

async function loadPage(page) {
  try {
    displayPage(page, await readPage(state.doc, page));
  } catch (error) {
    if (state.pageData?.revision !== state.info.revision) {
      state.pageData = state.selected = state.add = state.baseline = null;
      state.page = page;
      review.clearTarget();
      $("object-layer").replaceChildren();
      $("preview-error").hidden = false;
      document.body.classList.add("preview-unavailable");
      $("edit-status").textContent = "预览暂未加载，当前文档仍可导出";
      rememberDocument();
    }
    throw error;
  }
}

function displayPage(page, { info, image }) {
  document.body.classList.remove("preview-unavailable");
  $("preview-error").hidden = true;
  if (state.page !== page) $("document-area").scrollTo(0, 0);
  state.page = page;
  review.pageLoaded(info);
  state.pageData = info;
  state.info = { ...state.info, ...info };
  state.selected = null;
  state.add = null;
  state.baseline = null;
  image.id = "page-image";
  image.alt = "当前 PDF 页面预览";
  image.draggable = false;
  $("page-image").replaceWith(image);
  $("file-name").textContent = `${info.name} · ${info.page_count} 页`;
  rememberDocument();
  $("page-jump").value = page + 1;
  $("page-jump").max = info.page_count;
  $("page-total").textContent = `/ ${info.page_count} 页`;
  $("pages").querySelector("[aria-current]")?.removeAttribute("aria-current");
  const current = $("pages").querySelector(`[data-page="${page}"]`);
  current?.setAttribute("aria-current", "page");
  if (current) {
    const rail = current.closest(".pages");
    const box = current.getBoundingClientRect();
    const bounds = rail.getBoundingClientRect();
    if (box.top < bounds.top || box.bottom > bounds.bottom) {
      rail.scrollTop += box.top - bounds.top - (rail.clientHeight - box.height) / 2;
    }
  }
  fitPage();
  renderObjects();
  renderInspector();
  controls();
}

function fitPage() {
  if (!state.pageData) return;
  const zoom = $("zoom").value;
  const area = $("document-area");
  const css = getComputedStyle(area);
  const available = area.clientWidth - parseFloat(css.paddingLeft) - parseFloat(css.paddingRight);
  const pageHeight = area.clientHeight - $("page-status").offsetHeight - 30 - parseFloat(css.paddingBottom);
  let width = state.pageData.width * Number(zoom);
  if (zoom === "fit") width = available;
  if (zoom === "page") width = Math.min(available, Math.max(80, pageHeight) * state.pageData.width / state.pageData.height);
  $("page-wrap").style.width = `${width}px`;
}

function renderObjects() {
  const layer = $("object-layer");
  layer.replaceChildren();
  layer.classList.toggle("add-mode", state.mode === "add");
  const { width, height, objects } = state.pageData;
  const isReview = state.mode === "review";
  const visible = objects.filter((obj) => obj.kind === (isReview ? "text" : state.mode));
  const editableCount = visible.filter((obj) => obj.editable).length;
  $("object-count").textContent = state.mode === "text" ? `${editableCount} 段文字` : state.mode === "image" ? `${editableCount} 张图片` : "";
  $("mode-tip").textContent = state.mode === "text" ? "点选页面中的文字" : state.mode === "image" ? "点选页面中的独立图片" : state.mode === "add" ? "点选文字的起始位置" : isReview ? "点文字以高亮，点空白处贴便签" : "整理当前页";
  for (const object of visible) {
    if (!object.editable) continue;
    const button = document.createElement("button");
    const [x0, y0, x1, y1] = object.display_bbox;
    button.className = "object-hit";
    button.classList.toggle("selected", state.selected?.id === object.id);
    button.dataset.kind = object.kind;
    button.style.cssText = `left:${x0 / width * 100}%;top:${y0 / height * 100}%;width:${(x1 - x0) / width * 100}%;height:${(y1 - y0) / height * 100}%;`;
    button.title = isReview ? `高亮：${object.text}` : object.kind === "text" ? `修改：${object.text}` : `替换图片（${object.width} × ${object.height}）`;
    button.setAttribute("aria-label", button.title);
    button.addEventListener("click", (event) => {
      event.stopPropagation();
      if (state.busy || !leaveForm()) return;
      if (isReview) return review.pickText(object);
      state.selected = object;
      renderObjects();
      renderInspector();
    });
    layer.append(button);
  }
  if (isReview) review.drawBox(layer);
  if (state.add) {
    const marker = document.createElement("span");
    marker.className = "add-marker";
    marker.style.left = `${state.add.x / width * 100}%`;
    marker.style.top = `${state.add.y / height * 100}%`;
    layer.append(marker);
  }
}

function renderImportedFont() {
  const names = state.info?.imported_font_names ?? [];
  $("custom-font-option").hidden = !names.length;
  $("custom-font-option").textContent = names.length ? names[0].slice(0, 70) + "（已导入）" : "已导入字体";
}

function renderInspector() {
  const textMode = state.mode === "text" && state.selected?.kind === "text";
  const addMode = state.mode === "add" && state.add;
  const imageMode = state.mode === "image" && state.selected?.kind === "image";
  const pageMode = state.mode === "pages";
  const isReview = state.mode === "review";
  $("review-form").hidden = !isReview;
  if (isReview) review.panel();
  $("page-form").hidden = !pageMode;
  $("scan-word").hidden = state.mode !== "text" || state.pageData.objects.some(obj => obj.kind === "text" && obj.editable);
  $("page-meta").textContent = `第 ${state.page + 1} 页 · ${Math.round(state.pageData.width)} × ${Math.round(state.pageData.height)} pt`;
  $("inspector-title").textContent = { text: "编辑文字", image: "替换图片", add: "新增文字", pages: "整理页面", review: "审阅批注" }[state.mode];
  $("selection-empty").hidden = !!(textMode || addMode || imageMode || pageMode || isReview);
  $("text-form").hidden = !(textMode || addMode);
  $("image-form").hidden = !imageMode;
  $("form-error").hidden = true;
  state.baseline = null;
  if (textMode || addMode) {
    $("text-content").value = textMode ? state.selected.text : "";
    $("font-size").value = textMode ? state.selected.size : 14;
    $("text-color").value = textMode ? state.selected.color : "#111111";
    $("font").value = "auto";
    $("font-field").hidden = !textMode;
    $("import-font").hidden = !textMode || online;
    renderImportedFont();
    $("delete-text").hidden = !textMode;
    $("text-meta").textContent = textMode ? `原字体：${state.selected.font}${state.selected.font_embedded ? " · PDF 内嵌" : ""}` : `位置：${Math.round(state.add.x)}, ${Math.round(state.add.y)} pt`;
    $("font-note").textContent = textMode ? "原字体缺字时，保留原文并提示导入完整原字体。" : "在选定位置新增文字，可换行。此操作不会移除扫描图片里的原文字。";
    $("text-content").maxLength = addMode ? 2000 : 5000;
    state.baseline = formValue();
  } else if (imageMode) {
    $("image-meta").textContent = `原图尺寸：${state.selected.width} × ${state.selected.height} px`;
    $("image-reuse").hidden = state.selected.uses <= 1;
    $("image-reuse").textContent = `这张图片在文档中使用了 ${state.selected.uses} 次，替换后所有位置会同步更新。`;
  } else if (!pageMode && !isReview) {
    const heading = $("selection-empty").querySelector("h3");
    const copy = $("selection-empty").querySelector("p");
    $("selection-empty").querySelector(".selection-symbol").textContent = state.mode === "image" ? "▧" : state.mode === "add" ? "+" : "T";
    heading.textContent = state.mode === "text" ? "选择一段文字" : state.mode === "image" ? "选择一张图片" : "点选添加位置";
    const count = state.pageData.objects.filter((x) => x.kind === state.mode && x.editable).length;
    if (state.mode === "text" && !count) {
      heading.textContent = "没有可编辑的横排文字";
      copy.textContent = "这一页可能是扫描件、轮廓字或旋转文字。可将本页转为 Word，或切换「新增文字」补充内容。";
    } else if (state.mode === "image" && !count) {
      copy.textContent = "这一页没有可替换的独立图片。矢量图和嵌入式小图暂不支持。";
    } else {
      copy.textContent = state.mode === "text" ? "点击页面上的文字，就可以在这里修改。" : state.mode === "image" ? "点击页面上的图片，替换为你自己的图片。" : "在页面上点击一下，再输入想添加的文字。";
    }
  }
  controls();
}

function updateModes() {
  document.querySelectorAll("[data-mode]").forEach((el) => el.setAttribute("aria-pressed", String(el.dataset.mode === state.mode)));
}

async function applyTextChange(deleting = false) {
  if (!state.selected && !state.add) return;
  const payload = { page: state.page, revision: state.info.revision, text: deleting ? "" : $("text-content").value,
    size: Number($("font-size").value), color: $("text-color").value, font: $("font").value };
  const route = state.mode === "add" ? "/api/add-text" : "/api/text";
  if (state.mode === "add") Object.assign(payload, state.add);
  else payload.id = state.selected.id;
  const result = await api(route, payload);
  state.info = { ...state.info, ...result };
  buildPages([state.page]);
  await loadPage(state.page);
  $("edit-status").textContent = `修改已应用 · 尚未导出（版本 ${result.revision}）`;
  toast(deleting ? "已删除，可以撤销。" : state.mode === "add" ? "已添加文字。" : result.notice || "已替换原文字，请核对页面效果。");
}

function applyText(deleting = false) {
  return busy(() => applyTextChange(deleting), "正在应用文字修改…");
}

$("import-font").addEventListener("click", () => $("font-file").click());
$("font").addEventListener("change", () => {
  const font = $("font").value;
  $("font-note").textContent = font === "auto" ? "原字体缺字时，保留原文并提示导入完整原字体。"
    : font === "compatible" ? "宋体仍用宋体。换用近似字体时去掉原描边。"
    : "整段使用所选字体，不继承原有描边。";
});
$("font-file").addEventListener("change", ({ target }) => {
  const file = target.files[0];
  target.value = "";
  if (!file || !state.doc) return;
  return busy(async () => {
    const result = await api("/api/font", file, { revision: state.info.revision }, true);
    state.info = { ...state.info, ...result };
    renderImportedFont();
    $("form-error").hidden = true;
    toast("已导入字体。只用原字体模式会在应用修改时核对版本和字形。");
  }, "正在读取字体…");
});

function chooseFile(intent = "text") {
  $("pdf-file").dataset.intent = intent;
  $("pdf-file").click();
}
$("open").addEventListener("click", () => chooseFile());
$("choose").addEventListener("click", () => chooseFile());
document.querySelectorAll("[data-intent]").forEach(button => button.addEventListener("click", () => chooseFile(button.dataset.intent)));
$("demo").addEventListener("click", () => openDocument(null, true));
$("pdf-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  if (file) openDocument(file, false, event.target.dataset.intent || "text");
  event.target.value = "";
});
$("help").addEventListener("click", () => $("help-panel").showModal());
$("help-close").addEventListener("click", () => $("help-panel").close());

document.querySelectorAll("[data-page-action]").forEach((button) => {
  button.addEventListener("click", () => busy(async () => {
    const result = await api("/api/page-action", {
      page: state.page, action: button.dataset.pageAction, revision: state.info.revision,
    });
    await showPageChange(result, "页面已更新，可撤销");
  }));
});

async function showPageChange(result, message, changedPages = null) {
  state.info = { ...state.info, ...result };
  buildPages(changedPages);
  await loadPage(result.page);
  $("edit-status").textContent = message;
}
$("merge").addEventListener("click", () => $("merge-file").click());
$("merge-file").addEventListener("change", (event) => {
  const [file] = event.target.files;
  event.target.value = "";
  if (!file || state.busy) return;
  if (!validPdfUpload(file)) return;
  busy(async () => {
    const result = await api("/api/merge", file, { page: state.page, revision: state.info.revision }, true);
    await showPageChange(result, `已插入 ${result.added} 页，可撤销`);
  });
});
$("preview-retry").addEventListener("click", () => busy(() => loadPage(state.page)));
$("prev-page").addEventListener("click", () => navigatePage(state.page - 1));
$("next-page").addEventListener("click", () => navigatePage(state.page + 1));
$("page-navigation").addEventListener("submit", event => {
  event.preventDefault();
  navigatePage(Number($("page-jump").value) - 1);
});
try {
  const zoom = localStorage.getItem("studio-zoom");
  if ([...$("zoom").options].some(option => option.value === zoom)) $("zoom").value = zoom;
} catch { /* Zoom works without browser storage. */ }
$("zoom").addEventListener("change", () => {
  try { localStorage.setItem("studio-zoom", $("zoom").value); } catch {}
  fitPage();
});
new ResizeObserver(fitPage).observe($("document-area"));
document.querySelectorAll("[data-mode]").forEach((button) => button.addEventListener("click", () => {
  if (state.busy || !leaveForm()) return;
  review.clearTarget();
  state.mode = button.dataset.mode;
  state.selected = null;
  state.add = null;
  updateModes(); renderObjects(); renderInspector();
}));
$("object-layer").addEventListener("click", (event) => {
  if (!["review", "add"].includes(state.mode) || state.busy || !leaveForm()) return;
  const rect = $("object-layer").getBoundingClientRect();
  const x = (event.clientX - rect.left) / rect.width * state.pageData.width;
  const y = (event.clientY - rect.top) / rect.height * state.pageData.height;
  if (state.mode === "review") return review.pickPoint(x, y);
  state.add = { x, y };
  renderObjects(); renderInspector(); $("text-content").focus();
});
$("text-form").addEventListener("submit", (event) => { event.preventDefault(); applyText(); });
$("text-form").addEventListener("input", updateDocumentState);
$("delete-text").addEventListener("click", () => applyText(true));
$("replace-image").addEventListener("click", () => $("image-file").click());
$("image-file").addEventListener("change", (event) => {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || !state.selected || state.busy) return;
  if (file.size > 20 * 1024 ** 2) return toast("请选择 20 MB 以内的图片。", true);
  busy(async () => {
    const result = await api("/api/image", file, { page: state.page, id: state.selected.id, revision: state.info.revision }, true);
    state.info = { ...state.info, ...result };
    buildPages();
    await loadPage(state.page);
    $("edit-status").textContent = "图片已替换 · 尚未导出";
    toast("已替换图片，请核对页面中的比例。");
  });
});
async function history(redo) {
  if (state.busy || !leaveForm() || !(redo ? state.info?.can_redo : state.info?.can_undo)) return;
  await busy(async () => {
    state.info = { ...state.info, ...await api(redo ? "/api/redo" : "/api/undo", { revision: state.info.revision }) };
    buildPages(); await loadPage(Math.min(state.page, state.info.page_count - 1));
    $("edit-status").textContent = redo ? "已重做 · 尚未导出" : "已撤销 · 尚未导出";
  });
}
$("undo").addEventListener("click", () => history(false));
$("redo").addEventListener("click", () => history(true));
$("export").addEventListener("click", () => {
  if (state.busy || !state.doc) return;
  busy(async () => {
    await applyDraft();
    const response = await fetch(endpoint("/api/export", { revision: state.info.revision }));
    await saveDownload(response);
    state.exported = state.info.snapshot;
    rememberDocument();
    $("edit-status").textContent = "已生成下载文件，请确认浏览器下载完成";
    toast("已导出 PDF，原文件保留。");
  }, "正在生成 PDF 下载文件…");
});
async function saveDownload(response) {
  if (!response.ok) throw await responseError(response);
  const disposition = response.headers.get("Content-Disposition") || "";
  const name = disposition.match(/filename\*=UTF-8''(.+)$/i);
  if (!name) throw new Error("未收到下载文件，请重新导出。");
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = decodeURIComponent(name[1]);
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const formatDetails = {
  word: ["导出 Word", "重建可编辑的文字、表格和图片。无文字层的扫描页可识别为简体中文或英文段落。"],
  pdf: ["导出选页 PDF", "按填写的页码顺序生成独立 PDF。"],
  text: ["导出正文", "提取可复制的纯文本，扫描页自动进行 OCR。"],
  png: ["导出当前页 PNG", "以当前方向导出清晰页图，最长边不超过 2400 像素。"],
};

function updateConvertForm() {
  const kind = $("convert-form").elements.format.value;
  $("range-fields").hidden = kind === "png";
  $("custom-range").hidden = $("convert-scope").value !== "custom";
  $("ocr-choice").hidden = kind !== "word" && kind !== "text";
  $("convert-download").textContent = formatDetails[kind][0];
  $("format-note").textContent = formatDetails[kind][1];
  $("convert-message").hidden = true;
}
async function openConvert(scope) {
  if (!state.doc || state.busy) return;
  if (textDirty() || review.dirty()) {
    let applied = false;
    await busy(async () => { await applyDraft(); applied = true; }, "正在应用修改…");
    if (!applied) return;
  }
  $("convert-form").reset();
  $("convert-scope").value = scope;
  updateConvertForm();
  $("convert-panel").showModal();
}
$("convert").addEventListener("click", () => openConvert("all"));
$("scan-word").addEventListener("click", () => openConvert("current"));
$("convert-close").addEventListener("click", () => $("convert-panel").close());
$("convert-panel").addEventListener("cancel", event => { if (state.busy) event.preventDefault(); });
$("convert-form").addEventListener("change", updateConvertForm);
$("convert-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const kind = $("convert-form").elements.format.value;
  const scope = kind === "png" ? "current" : $("convert-scope").value;
  const range = scope === "all" ? "all" : scope === "current" ? String(state.page + 1) : $("convert-range").value.trim();
  busy(async () => {
    const message = $("convert-message");
    message.hidden = false;
    message.textContent = online ? "正在转换，请保持页面打开…" : "正在本机转换，请稍候…";
    $("convert-download").textContent = "处理中…";
    try {
      const response = await fetch(endpoint("/api/convert"), {
        method: "POST", headers: { "X-Editor-Request": "1", "Content-Type": "application/json" },
        body: JSON.stringify({ format: kind, range, revision: state.info.revision, force_ocr: $("force-ocr").checked }),
      });
      await saveDownload(response);
      $("convert-panel").close();
      const notice = decodeURIComponent(response.headers.get("X-Export-Note") || "已生成下载文件。");
      $("edit-status").textContent = notice;
      toast(notice);
    } catch (error) {
      message.textContent = error.message;
    } finally {
      $("convert-download").textContent = formatDetails[kind][0];
    }
  });
});
$("close").addEventListener("click", () => {
  if (!leaveDocument()) return;
  busy(async () => {
    await api("/api/close", { revision: state.info.revision });
    previewCache.clear();
    Object.assign(state, { doc: null, info: null, pageData: null, selected: null, baseline: null });
    $("workspace").hidden = true; $("welcome").hidden = false; $("export").hidden = true;
    document.body.classList.remove("editing", "preview-unavailable");
    $("preview-error").hidden = true;
    $("open").hidden = $("file-info").hidden = $("page-form").hidden = true;
    $("text-form").hidden = $("image-form").hidden = $("convert").hidden = true;
    review.clearDocument();
    rememberDocument();
    if (upgradeUrl) location.replace(upgradeUrl);
    $("choose").focus();
    $("pages").replaceChildren(); $("object-layer").replaceChildren(); $("page-image").removeAttribute("src");
  });
});
let dragDepth = 0;
document.addEventListener("dragenter", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  dragDepth++;
  document.body.classList.add("dragging");
});
document.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) document.body.classList.remove("dragging");
});
document.addEventListener("dragover", (event) => {
  if (event.dataTransfer.types.includes("Files")) event.preventDefault();
});
document.addEventListener("drop", (event) => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  dragDepth = 0;
  document.body.classList.remove("dragging");
  const [file] = event.dataTransfer.files;
  if (file && !document.querySelector("dialog[open]")) openDocument(file);
});
document.addEventListener("keydown", (event) => {
  if (event.isComposing || !(event.metaKey || event.ctrlKey) || document.querySelector("dialog[open]")) return;
  const key = event.key.toLowerCase();
  if (key === "o" || (key === "s" && state.doc)) {
    event.preventDefault();
    if (!state.busy) { if (key === "o") chooseFile(); else $("export").click(); }
  } else if (key === "f" && state.doc && !document.body.classList.contains("legacy-review")) {
    event.preventDefault();
    if (state.busy) return;
    if (state.mode !== "review") document.querySelector('[data-mode="review"]').click();
    if (state.mode === "review") { $("query").focus(); $("query").select(); }
  } else if (key === "z" && state.doc && !/INPUT|TEXTAREA|SELECT/.test(document.activeElement.tagName)) {
    event.preventDefault();
    history(event.shiftKey);
  }
});
$("open-key").textContent = /Mac/i.test(navigator.platform) ? "⌘ O" : "Ctrl O";
async function restoreDocument() {
  let saved;
  try { saved = JSON.parse(sessionStorage.getItem("pdf-session")); } catch { return; }
  if (!saved?.doc) return;
  await busy(async () => {
    let info;
    try { info = await api("/api/info", undefined, { doc: saved.doc }); }
    catch { return; }
    await showDocument(info, saved.page, saved.exported);
    $("edit-status").textContent = "已恢复本次编辑";
  });
}
async function startStudio() {
  // A previous service can still hold unsaved PDFs in memory during an upgrade.
  // New tabs use the current service; an existing tab keeps its document and export button.
  try {
    const health = await api("/api/health");
    online = health.mode === "online";
    maxUploadMB = health.max_upload_mb || 100;
    $("service-label").textContent = online ? "在线工作室" : "本机运行";
    $("service-intro").textContent = online ? "在线编辑、批注与转换 PDF。" : "在本机编辑、批注与转换 PDF。";
    $("upload-limit").textContent = `最大 ${maxUploadMB} MB`;
    $("service-status").textContent = online ? "服务器临时处理 · 请及时导出" : "本机处理";
    const privacy = online
      ? "文件上传至服务器内存处理，关闭文档或闲置 30 分钟后清理。请及时导出；敏感文件建议使用本机版。"
      : "文件仅在本机内存中处理，不上传服务器。关闭文档或停止服务后清理，请及时导出。";
    $("privacy-note").textContent = privacy;
    $("privacy-help").textContent = privacy + (online ? " 在线版单份最多 200 页，Word / 正文每次最多转换 30 页。" : "");
    if (!health.api_version) document.body.classList.add("legacy-service");
    if ((health.api_version || 1) < 3) document.body.classList.add("legacy-review");
    if (!online && (health.api_version || 1) < 14) {
      const record = await fetch("/local-instance.json").then(r => r.json());
      if (Number.isInteger(record.port) && record.port > 0 && record.port <= 65535 && +location.port !== record.port) {
        const target = new URL(location.href);
        target.port = record.port;
        upgradeUrl = target.href;
        $("upgrade-link").href = upgradeUrl;
        $("upgrade-link").hidden = false;
      }
    }
  } catch { /* A standalone checkout has no prior instance to migrate. */ }
  await restoreDocument();
  if (upgradeUrl && !state.doc) location.replace(upgradeUrl);
}
review.init();
startStudio();
window.addEventListener("beforeunload", (event) => {
  const pending = textDirty();
  if (state.info && (state.info.snapshot !== state.exported || pending || review.dirty())) { event.preventDefault(); event.returnValue = ""; }
});
