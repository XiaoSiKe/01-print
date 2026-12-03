const assert = require("node:assert/strict");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const { mkdtemp, rm } = require("node:fs/promises");
const { tmpdir } = require("node:os");
const path = require("node:path");
const readline = require("node:readline");
const { chromium } = require("playwright-core");

const root = path.resolve(__dirname, "..");
const python = process.env.PYTHON || path.join(root, ".venv", "bin", "python");
const sample = path.join(root, "samples", "形态研究.pdf");

async function fontPreservationFlow(browser, url, dir) {
  const source = path.join(dir, "font-subset.pdf");
  const size = Number(execFileSync(python, ["-c", [
    "import pymupdf as f, sys",
    "d=f.open(); p=d.new_page()",
    "p.insert_font(fontname='original', fontbuffer=f.Font('china-s').buffer)",
    "p.insert_text((40,80), '中文正文 ABC', fontname='original', fontsize=15.234567)",
    "d.subset_fonts(); d.save(sys.argv[1]); d.close()",
    "with f.open(sys.argv[1]) as d: print(d[0].get_text('dict')['blocks'][0]['lines'][0]['spans'][0]['size'])",
  ].join("\n"), source], { encoding: "utf8" }).trim());
  const page = await browser.newPage({ acceptDownloads: true });
  page.on("dialog", dialog => dialog.accept());
  try {
    await page.goto(url);
    await page.locator("#pdf-file").setInputFiles(source);
    await page.waitForSelector('.object-hit[title*="中文正文"]');
    await page.click('.object-hit[title*="中文正文"]');
    assert.equal(Number(await page.locator("#font-size").inputValue()), size);
    assert.equal(await page.locator("#font").inputValue(), "auto");
    assert.match(await page.locator('#font option[value="china-ss"]').textContent(), /宋体/);
    assert.match(await page.locator('#font option[value="china-s"]').textContent(), /黑体/);
    await page.fill("#text-content", "正文中文 ABC");
    const changed = page.waitForResponse(r => new URL(r.url()).pathname === "/api/text");
    await page.click("#apply");
    assert.equal((await (await changed).json()).exact_font, true);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.match(await page.locator("#toast").textContent(), /保留原字体/);
    const download = page.waitForEvent("download");
    await page.click("#export");
    const exported = path.join(dir, "font-preserved.pdf");
    await (await download).saveAs(exported);
    execFileSync(python, ["-c", [
      "import pymupdf as f, sys",
      "with f.open(sys.argv[1]) as actual, f.open() as expected:",
      "    p=expected.new_page(); p.insert_font(fontname='reference', fontbuffer=f.Font('china-s').buffer)",
      "    p.insert_text((40,80), '正文中文 ABC', fontname='reference', fontsize=float(sys.argv[2]))",
      "    clip=f.Rect(20,40,360,110); scale=f.Matrix(2,2)",
      "    assert actual[0].get_text().strip() == '正文中文 ABC'",
      "    assert actual[0].get_pixmap(clip=clip,matrix=scale).samples == p.get_pixmap(clip=clip,matrix=scale).samples",
    ].join("\n"), exported, String(size)]);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    await page.click('.object-hit[title*="正文中文"]');
    const replacement = "正文新增𠮷𰻞 ABC·€";
    await page.fill("#text-content", replacement);
    await page.click("#apply");
    await page.waitForSelector("#form-error:not([hidden])");
    assert.match(await page.locator("#form-error").textContent(), /原文未改/);
    assert.equal(await page.locator("#text-content").inputValue(), replacement);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    await page.selectOption("#font", "compatible");
    const fallback = page.waitForResponse(r => new URL(r.url()).pathname === "/api/text");
    await page.click("#apply");
    assert.equal((await (await fallback).json()).font_fallback, true);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.match(await page.locator("#toast").textContent(), /整段统一使用/);
    assert.equal(await page.getByRole("button", { name: `修改：${replacement}`, exact: true }).count(), 1);
    const fallbackDownload = page.waitForEvent("download");
    await page.click("#export");
    const fallbackPdf = path.join(dir, "one-font.pdf");
    await (await fallbackDownload).saveAs(fallbackPdf);
    execFileSync(python, ["-c", [
      "import pymupdf as f, sys",
      "with f.open(sys.argv[1]) as d:",
      "    p = d[0]; assert p.get_text().strip() == sys.argv[2]",
      "    traces = p.get_texttrace()",
      "    assert len(traces) == 1, traces",
      "    assert traces[0]['type'] == 0 and not traces[0]['flags'] & 16",
    ].join("\n"), fallbackPdf, replacement]);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    if (!process.env.PUBLIC_ORIGIN) {
      const font = path.join(dir, "original-full.ttf");
      execFileSync(python, ["-c", "import sys,pymupdf as f; from pathlib import Path; Path(sys.argv[1]).write_bytes(f.Font('cjk').buffer)", font]);
      await page.locator("#pdf-file").setInputFiles(source);
      await page.getByRole("button", { name: "修改：中文正文 ABC", exact: true }).click();
      assert(await page.locator("#import-font").isVisible());
      const imported = page.waitForResponse(r => new URL(r.url()).pathname === "/api/font");
      await page.locator("#font-file").setInputFiles(font);
      assert.equal((await imported).status(), 200);
      await page.waitForFunction(() => !document.body.classList.contains("busy"));
      assert.match(await page.locator("#custom-font-option").textContent(), /Droid Sans Fallback/);
      await page.fill("#text-content", "姓名中文 ABC");
      const originalFont = page.waitForResponse(r => new URL(r.url()).pathname === "/api/text");
      await page.click("#apply");
      assert.equal((await (await originalFont).json()).exact_font, true);
      await page.waitForFunction(() => !document.body.classList.contains("busy"));
    }
    await page.click("#close");
  } finally {
    await page.close();
  }
}

async function experienceFlow(browser, url, dir) {
  const page = await browser.newPage({ acceptDownloads: true });
  let acceptLeave = false;
  page.on("dialog", dialog => acceptLeave ? dialog.accept() : dialog.dismiss());
  try {
    await page.goto(url);
    await page.route("**/api/demo?**", async route => {
      await new Promise(resolve => setTimeout(resolve, 800));
      await route.continue();
    });
    await page.click("#demo");
    await page.waitForSelector("#work-feedback:not([hidden])");
    assert.match(await page.locator("#work-message").textContent(), /正在打开 PDF/);
    await page.waitForSelector(".object-hit");
    await page.unroute("**/api/demo?**");
    assert.equal(await page.locator("#zoom").inputValue(), "fit");
    await page.selectOption("#zoom", "1.25");
    await page.reload();
    await page.waitForSelector(".object-hit");
    assert.equal(await page.locator("#zoom").inputValue(), "1.25");
    await page.selectOption("#zoom", "fit");
    await page.fill("#page-jump", "2");
    await page.press("#page-jump", "Enter");
    await page.waitForFunction(() => document.querySelector('#pages [aria-current]').dataset.page === "1");
    let previews = 0;
    page.on("request", request => {
      const u = new URL(request.url());
      if (u.pathname === "/api/preview" && !u.searchParams.has("thumb")) previews++;
    });
    await page.click("#prev-page");
    await page.waitForSelector('.object-hit[title*="会议时间"]');
    assert.equal(previews, 0, "An unchanged page reuses its decoded preview");
    await page.click('.object-hit[title*="会议时间"]');
    await page.fill("#text-content", "会议时间：体验优化");
    assert.match(await page.locator("#export").textContent(), /应用并导出/);
    await page.click("#next-page");
    assert.equal(await page.locator("#page-jump").inputValue(), "1");
    assert.equal(await page.locator("#text-content").inputValue(), "会议时间：体验优化");
    const downloaded = page.waitForEvent("download");
    await page.click("#export");
    const pdf = path.join(dir, "experience.pdf");
    await (await downloaded).saveAs(pdf);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.match(await page.locator("#document-state").textContent(), /已导出/);
    execFileSync(python, ["-c", "import sys,pymupdf; d=pymupdf.open(sys.argv[1]); assert '会议时间：体验优化' in d[0].get_text()", pdf]);
    await page.click('.object-hit[title*="体验优化"]');
    await page.fill("#text-content", "太长".repeat(100));
    let exports = 0;
    const countExports = request => { if (new URL(request.url()).pathname === "/api/export") exports++; };
    page.on("request", countExports);
    await page.click("#export");
    await page.waitForSelector("#form-error:not([hidden])");
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.equal(exports, 0, "Invalid drafts never download a stale copy");
    assert.equal(await page.locator("#text-content").inputValue(), "太长".repeat(100));
    acceptLeave = true;
    await page.click('[data-mode="review"]');
    await page.click("#sticky-top");
    await page.fill("#review-note", "导出前自动保存的便签");
    assert.match(await page.locator("#export").textContent(), /保存并导出/);
    const annotated = page.waitForEvent("download");
    await page.click("#export");
    const noted = path.join(dir, "experience-note.pdf");
    await (await annotated).saveAs(noted);
    execFileSync(python, ["-c", "import sys,pymupdf; d=pymupdf.open(sys.argv[1]); assert any(a.info['content']=='导出前自动保存的便签' for a in d[0].annots())", noted]);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    await page.click('[data-mode="text"]');
    await page.click('.object-hit[title*="体验优化"]');
    await page.fill("#text-content", "会议时间：转换携带修改");
    await page.click("#convert");
    await page.waitForSelector("#convert-panel[open]");
    await page.click('label:has(input[value="pdf"])');
    const converted = page.waitForEvent("download");
    await page.click("#convert-download");
    const changed = path.join(dir, "experience-convert.pdf");
    await (await converted).saveAs(changed);
    execFileSync(python, ["-c", "import sys,pymupdf; d=pymupdf.open(sys.argv[1]); assert '会议时间：转换携带修改' in d[0].get_text()", changed]);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    const longPdf = path.join(dir, "long-navigation.pdf");
    execFileSync(python, ["-c", "import sys,pymupdf; d=pymupdf.open(); [d.new_page().insert_text((50,50),'Page '+str(i+1)) for i in range(30)]; d.save(sys.argv[1]); d.close()", longPdf]);
    await page.locator("#pdf-file").setInputFiles(longPdf);
    await page.waitForFunction(() => document.querySelectorAll('.page-thumb').length === 30);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    await page.fill("#page-jump", "25");
    await page.press("#page-jump", "Enter");
    await page.waitForFunction(() => document.querySelector('#pages [aria-current]').dataset.page === "24");
    assert(await page.locator('#pages [aria-current]').evaluate(node => {
      const box = node.getBoundingClientRect(), rail = node.closest('.pages').getBoundingClientRect();
      return box.top >= rail.top && box.bottom <= rail.bottom;
    }));
    const thumb = await page.$('.page-thumb[data-page="0"]');
    await page.click('[data-mode="pages"]');
    await page.click('[data-page-action="rotate"]');
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert(await thumb.evaluate(node => node.isConnected), "Page edits retain existing thumbnail nodes");
    for (const viewport of [{width:375,height:812}, {width:844,height:390}, {width:390,height:844}]) {
      await page.setViewportSize(viewport);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    }
    for (const selector of ["#export", "#convert", "#prev-page", "#next-page", "#close"]) {
      assert((await page.locator(selector).boundingBox()).height >= 44, selector + " touch height");
    }
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await page.click("#close");
  } finally { await page.close(); }
}

async function uploadAndProxyErrors(browser, url) {
  const page = await browser.newPage();
  page.on("dialog", dialog => dialog.accept());
  try {
    await page.route("**/api/health", route => route.fulfill({ json: {
      mode: "online", max_upload_mb: 20, api_version: 14,
    } }));
    await page.goto(url);
    await page.waitForFunction(() => document.querySelector("#upload-limit").textContent === "最大 20 MB");
    await page.route("**/api/demo?**", route => route.fulfill({
      status: 429, contentType: "text/html", body: "<h1>Too Many Requests</h1>",
    }));
    await page.click("#demo");
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.match(await page.locator("#toast").textContent(), /请求过于频繁/);
    await page.unroute("**/api/demo?**");
    await page.click("#demo");
    await page.waitForSelector(".object-hit");
    await page.click('[data-mode="pages"]');
    let uploads = 0;
    await page.route("**/api/merge?**", route => {
      uploads++;
      return route.fulfill({ status: 413, contentType: "text/html", body: "<h1>Too Large</h1>" });
    });
    await page.locator("#merge-file").setInputFiles({
      name: "too-large.pdf", mimeType: "application/pdf", buffer: Buffer.alloc(21 * 1024 ** 2),
    });
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.equal(uploads, 0);
    assert.match(await page.locator("#toast").textContent(), /20 MB/);
    await page.locator("#merge-file").setInputFiles({
      name: "notes.txt", mimeType: "text/plain", buffer: Buffer.from("notes"),
    });
    assert.equal(uploads, 0);
    assert.match(await page.locator("#toast").textContent(), /请选择 PDF/);
    await page.route("**/api/export?**", route => route.fulfill({
      status: 502, contentType: "text/html", body: "<h1>Bad Gateway</h1>",
    }));
    await page.click("#export");
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.match(await page.locator("#toast").textContent(), /服务暂时不可用/);
    await page.click("#close");
  } finally {
    await page.close();
  }
}

async function previewRecovery(browser, url) {
  const page = await browser.newPage();
  page.on("dialog", dialog => dialog.accept());
  try {
    await page.goto(url);
    await page.click("#demo");
    await page.waitForSelector(".object-hit");
    const previous = new URL(await page.locator("#page-image").getAttribute("src"), url).searchParams.get("doc");
    const status = id => page.request.get(url + "/api/info?doc=" + id).then(r => r.status());
    await page.click('[data-mode="review"]');
    assert(await page.locator("#review-note").isDisabled());
    await page.click("#sticky-top");
    assert(await page.locator("#review-note").isEnabled());
    await page.click('[data-mode="text"]');
    await page.click('.object-hit[title*="会议时间"]');
    await page.fill("#text-content", "预览恢复测试");

    const previewPattern = "**/api/preview?**";
    let requestedDocument;
    const failPreview = route => {
      const params = new URL(route.request().url()).searchParams;
      if (params.has("thumb")) return route.continue();
      requestedDocument = params.get("doc");
      return route.abort();
    };
    await page.route(previewPattern, failPreview);
    const discarded = page.waitForResponse(r => new URL(r.url()).pathname === "/api/close");
    await page.locator("#pdf-file").setInputFiles(sample);
    await discarded;
    assert.notEqual(requestedDocument, previous);
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.equal(await status(previous), 200);
    assert.equal(await status(requestedDocument), 400);
    assert.equal(await page.locator("#text-content").inputValue(), "预览恢复测试");
    assert.equal(new URL(await page.locator("#page-image").getAttribute("src"), url).searchParams.get("doc"), previous);

    await page.click("#apply");
    await page.waitForSelector("#preview-retry");
    assert.equal(await page.locator(".object-hit").count(), 0);
    assert(!(await page.locator("#page-wrap").isVisible()));
    assert(await page.locator('[data-mode="text"]').isDisabled());
    assert(await page.locator("#export").isEnabled());
    await page.unroute(previewPattern);
    await page.click("#preview-retry");
    await page.waitForSelector('.object-hit[title*="预览恢复测试"]');

    await page.route(previewPattern, failPreview);
    await page.reload();
    await page.waitForSelector("#preview-retry");
    await page.unroute(previewPattern);
    await page.click("#preview-retry");
    await page.waitForSelector('.object-hit[title*="预览恢复测试"]');
    await page.locator("#pdf-file").setInputFiles(sample);
    await page.waitForSelector('.object-hit[title*="会议时间"]');
    await page.waitForFunction(() => !document.body.classList.contains("busy"));
    assert.equal(await status(previous), 400);
    await page.click("#close");
  } finally {
    await page.close();
  }
}

async function run() {
  const dir = await mkdtemp(path.join(tmpdir(), "studio-test-"));
  const server = spawn(python, ["app.py", "--no-browser", "--port", "0", ...(process.env.PUBLIC_ORIGIN ? ["--public-origin", process.env.PUBLIC_ORIGIN] : [])], { cwd: root, stdio: ["ignore", "pipe", "inherit"] });
  const stopped = once(server, "exit");
  let browser;
  try {
    const lines = readline.createInterface({ input: server.stdout });
    const [first] = await Promise.race([
      once(lines, "line"),
      stopped.then(() => { throw new Error("测试服务启动失败"); }),
    ]);
    const url = first.match(/http:\/\/127\.0\.0\.1:\d+/)[0];
    lines.close();
    browser = await chromium.launch(process.env.CHROME_BIN ? { executablePath: process.env.CHROME_BIN } : { channel: "chrome" });
    const page = await browser.newPage({ viewport: { width: 1280, height: 720 }, colorScheme: "light", acceptDownloads: true });
    const errors = [];
    const external = [];
    page.on("pageerror", err => errors.push(err.message));
    page.on("console", msg => { if (msg.type() === "error") errors.push(msg.text()); });
    await page.route("**/*", route => {
      if (route.request().url().startsWith(url + "/")) return route.continue();
      external.push(route.request().url());
      return route.abort();
    });
    page.on("dialog", dialog => dialog.accept());
    const ready = () => page.waitForFunction(() => !document.body.classList.contains("busy"));
    const click = async selector => { await page.locator(selector).click(); await ready(); };
    const fits = async () => assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    const thumbnails = () => page.locator(".page-thumb").count();

    await page.goto(url);
    await fits();
    assert(await page.locator(".header .brand-light").isVisible());
    assert.match(await page.locator('.header .brand-light img:visible').getAttribute("src"), /huoye-(lockup|name)-black\.svg/);
    assert((await page.locator(".header .brand-light").boundingBox()).width >= 180);
    assert.equal(await page.locator('.home-foot img[src*="horizontal-"]').count(), 0);
    assert.equal(await page.locator('.author-credit img').getAttribute('alt'), '零一扬头像');
    await click("#theme-toggle");
    await page.reload();
    assert(await page.locator(".header .brand-dark").isVisible());
    assert.match(await page.locator('link[rel="icon"]').getAttribute("href"), /huoye-symbol-white\.svg/);
    assert.equal(await page.locator("#theme-toggle").getAttribute("aria-pressed"), "true");
    await click("#help");
    assert(await page.locator("#help-panel").isVisible());
    await page.keyboard.press("Escape");
    assert(!(await page.locator("#help-panel").isVisible()));
    await click("#demo");
    assert.equal(await thumbnails(), 2);
    assert(await page.locator("#page-image").evaluate(img => img.complete && img.naturalWidth > 0));

    await click('.object-hit[title*="会议时间"]');
    await page.fill("#text-content", "会议时间：周五下午");
    await click("#apply");
    assert.equal(await page.locator('.object-hit[title*="周五下午"]').count(), 1);
    await click("#undo");
    assert.equal(await page.locator('.object-hit[title*="周五下午"]').count(), 0);
    await click("#redo");
    await page.reload();
    await page.waitForSelector('.object-hit[title*="周五下午"]');
    await ready();

    await click('[data-mode="image"]');
    await click('.object-hit[data-kind="image"]');
    await page.locator("#image-file").setInputFiles(path.join(root, "static", "sample-cover.png"));
    await ready();
    await click('[data-mode="pages"]');
    await click('[data-page-action="insert"]');
    assert.equal(await thumbnails(), 3);
    await click('[data-page-action="rotate"]');
    await click('[data-mode="add"]');
    await page.locator("#object-layer").click({ position: { x: 30, y: 35 } });
    await page.fill("#text-content", "新增备注");
    await click("#apply");
    await click('[data-mode="pages"]');
    await click('[data-page-action="delete"]');
    assert.equal(await thumbnails(), 2);
    await click("#undo");
    assert.equal(await thumbnails(), 3);

    const downloadPromise = page.waitForEvent("download");
    await click("#export");
    const download = await downloadPromise;
    assert.equal(download.suggestedFilename(), "形态研究-已编辑.pdf");
    const output = path.join(dir, download.suggestedFilename());
    await download.saveAs(output);
    execFileSync(python, ["-c", [
      "import sys, pymupdf as f",
      "with f.open(sys.argv[1]) as doc:",
      "    assert len(doc) == 3 and doc[1].rotation == 90",
      "    assert '新增备注' in doc[1].get_text()",
      "    assert '会议时间：周五下午' in doc[0].get_text()",
      "    assert '2026 年 12 月 01 日' not in doc[0].get_text()",
      "    assert doc[0].get_image_info()[0]['width'] == 833",
      "with f.open(sys.argv[2]) as original:",
      "    assert len(original) == 2 and '2026 年 12 月 01 日' in original[0].get_text()",
    ].join("\n"), output, sample]);

    await click("#close");
    const chooserPromise = page.waitForEvent("filechooser");
    await page.click("#choose");
    await (await chooserPromise).setFiles(output);
    await page.waitForSelector('.object-hit[title*="周五下午"]');
    await ready();
    assert.equal(await thumbnails(), 3);
    await fits();
    const scanPath = path.join(dir, "扫描测试.pdf");
    execFileSync(python, ["-c", "from tests.test_conversions import scanned_pdf; import pathlib, sys; pathlib.Path(sys.argv[1]).write_bytes(scanned_pdf())", scanPath], { cwd: root });
    await click('[data-mode="pages"]');
    const mergeChooser = page.waitForEvent("filechooser");
    await page.click("#merge");
    await (await mergeChooser).setFiles(scanPath);
    await page.waitForFunction(() => document.querySelectorAll(".page-thumb").length === 4);
    await ready();
    await click('[data-page-action="later"]');
    assert.equal(await page.locator('[aria-current="page"]').getAttribute("data-page"), "2");
    await click('[data-page-action="earlier"]');
    assert.equal(await page.locator('[aria-current="page"]').getAttribute("data-page"), "1");
    await click('[data-mode="text"]');
    await click("#scan-word");
    assert.equal(await page.locator("#convert-scope").inputValue(), "current");

    const getExport = async () => {
      const next = page.waitForEvent("download");
      await click("#convert-download");
      const file = await next;
      const target = path.join(dir, file.suggestedFilename());
      await file.saveAs(target);
      return target;
    };
    const wordFile = await getExport();
    await click("#convert");
    await click('label:has(input[value="pdf"])');
    await page.selectOption("#convert-scope", "custom");
    await page.fill("#convert-range", "4,1");
    const extracted = await getExport();
    await click("#convert");
    await click('label:has(input[value="text"])');
    await page.selectOption("#convert-scope", "current");
    const textFile = await getExport();
    await click("#convert");
    await click('label:has(input[value="png"])');
    const pngFile = await getExport();
    execFileSync(python, ["-c", [
      "from pathlib import Path",
      "import sys, pymupdf as f",
      "from docx import Document",
      "word = Document(sys.argv[1])",
      "assert any('OFFLINE EDITABLE TEXT' in p.text for p in word.paragraphs)",
      "with f.open(sys.argv[2]) as pdf:",
      "    assert len(pdf) == 2 and 'Field notes' in pdf[0].get_text()",
      "    assert '周五下午' in pdf[1].get_text()",
      "assert '本地文字识别' in ''.join(Path(sys.argv[3]).read_text(encoding='utf-8-sig').split())",
      "pic = f.Pixmap(sys.argv[4]); assert pic.width > pic.height",
    ].join("\n"), wordFile, extracted, textFile, pngFile]);
    await click('[data-mode="review"]');
    await page.fill("#query", "STUDIO ARCHIVE");
    await click("#search-form button");
    assert.match(await page.locator("#search-status").textContent(), /1 \/ 2/);
    await click("#next-hit");
    assert.equal(await page.locator('[aria-current="page"]').getAttribute("data-page"), "3");
    await page.fill("#review-note", "核对页眉");
    await click("#save-mark");
    assert.match(await page.locator("#marks-list").textContent(), /核对页眉/);
    await click(".mark-hit");
    await page.fill("#review-note", "页眉已确认");
    await click("#save-mark");
    await click("#sticky-top");
    await page.fill("#review-note", "请确认第二段文字");
    await click("#save-mark");
    assert.equal(await page.locator(".mark-row").count(), 2);
    await click(".mark-row:last-child");
    await click("#delete-mark");
    assert.equal(await page.locator(".mark-row").count(), 1);
    await click("#undo");
    assert.equal(await page.locator(".mark-row").count(), 2);
    await click('[data-mode="pages"]');
    await click("#number-pages");
    await page.fill("#number-range", "1,4");
    await page.fill("#number-start", "91");
    await click('#number-form [type="submit"]');
    const reviewedDownload = page.waitForEvent("download");
    await click("#export");
    const reviewedFile = path.join(dir, "reviewed.pdf");
    await (await reviewedDownload).saveAs(reviewedFile);
    execFileSync(python, ["-c", [
      "import pymupdf as f, sys",
      "with f.open(sys.argv[1]) as doc:",
      "    assert doc[0].search_for('91') and doc[3].search_for('92')",
      "    assert {a.info['content'] for a in doc[3].annots()} == {'页眉已确认', '请确认第二段文字'}",
    ].join("\n"), reviewedFile]);
    await page.setViewportSize({ width: 390, height: 844 });
    await fits();
    await click('.page-thumb[data-page="2"]');
    await click("#close");
    await fits();
    assert(await page.locator("#choose").isVisible());
    const quickOpen = page.waitForEvent("filechooser");
    await page.click('[data-intent="word"]');
    await (await quickOpen).setFiles(sample);
    await page.waitForSelector("#convert-panel[open]");
    assert.equal(await page.locator('input[name="format"]:checked').inputValue(), "word");
    await click("#convert-close");
    await fits();
    await click("#theme-toggle");
    assert(await page.locator(".header .brand-light").isVisible());
    assert.equal(await page.locator("#page-image").evaluate(img => getComputedStyle(img).filter), "none");
    await click("#close");
    await uploadAndProxyErrors(browser, url);
    await fontPreservationFlow(browser, url, dir);
    await experienceFlow(browser, url, dir);
    await previewRecovery(browser, url);
    assert.deepEqual(errors, []);
    assert.deepEqual(external, []);
    console.log("浏览器验证通过：页脚 Logo 移除、原字体保留、精确字号、缺字提示、导出字体像素对比、说明、示例、原文修改、换图、增删旋转页、新增中文、撤销重做、刷新恢复、下载回读、文件选择、中英文 OCR 转 Word、合并、调序、选页 PDF、TXT、PNG、主题记忆、跨页查找、批注读写、连续页码、首页快捷入口及窄屏布局。全部网页请求均在本机。");
  } finally {
    if (browser) await browser.close();
    server.kill();
    await stopped;
    await rm(dir, { recursive: true, force: true });
  }
}
run().catch(err => { console.error(err); process.exitCode = 1; });
