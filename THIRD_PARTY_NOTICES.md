# 开源来源与许可证

本工作室是 [RonnyM82/Open-Source-PDF-Editor](https://github.com/RonnyM82/Open-Source-PDF-Editor/tree/9f0c10dec16b43766bc4a37428c1bd19dae21182) 的网页工作室二次开发，提供本机与服务器两种运行模式。Git 远端名为 `upstream`，上游基线提交为 `9f0c10dec16b43766bc4a37428c1bd19dae21182`。仓库仅保留网页使用的 `src/pdfcore` 引擎模块；桌面端、Windows 打包脚本、旧站点和对应测试可从上游固定提交及 Git 历史恢复。

Copyright (C) 2026 PDF Editor contributors. 上游版权声明和 AGPL-3.0-or-later 许可全文保存在 [NOTICE](NOTICE) 与 [LICENSE](LICENSE) 中。NOTICE 保留上游桌面发行版的完整组件清单。

2026-12-01 本地改动包括黑白中文界面、本机 HTTP 接口、按标签页独立的内存会话、中文文字输入、导出和页面操作的浏览器适配。上游 `textedit.py` 的文字提取路径跳过嵌入图片字节，以减少读页面时的内存开销。

- 运行依赖为 [PyMuPDF](https://github.com/pymupdf/PyMuPDF)，固定版本 1.28.2，使用 AGPL 开源发行包。
- 字形检查、字体子集、字重实例化和同风格字形合并使用 [fontTools](https://github.com/fonttools/fonttools)，MIT 许可。Python 3.10 使用 4.65.0，Python 3.11 及以上使用 4.69.1。
- 随项目离线使用的 [Noto CJK](https://github.com/notofonts/noto-cjk) 和 [遍黑体](https://github.com/Losketch/Plangothic-Project) 字体采用 SIL Open Font License 1.1。版本、校验值和许可位于 [resources/fonts](resources/fonts/SOURCES.md)。
- 宋体扩展字形使用 [字雲明朝 Jigmo](https://kamichikoichi.github.io/jigmo/) 2025-09-12 版的 Jigmo2 和 Jigmo3，CC0 1.0。版本与校验记录同上。
- 浏览器回归测试使用 [Microsoft Playwright](https://github.com/microsoft/playwright)，Apache-2.0 许可。运行工作室无需安装 Node.js 或 Playwright。
- 《形态研究》是本地制作的示例文档，首页预览来自该 PDF 的第一页。

## 转换与 OCR

- Word 版式转换使用 [ArtifexSoftware/pdf2docx](https://github.com/ArtifexSoftware/pdf2docx)，版本 0.5.13，MIT 许可。编辑段落写入使用 [python-openxml/python-docx](https://github.com/python-openxml/python-docx)，版本 1.2.0，MIT 许可。发行包自带各自许可。
- OCR 使用 PyMuPDF 内置的 Tesseract 接口。简体中文与英文识别模型取自 [tesseract-ocr/tessdata_fast 的固定提交](https://github.com/tesseract-ocr/tessdata_fast/tree/87416418657359cb625c412a48b6e1d6d41c29bd)。模型与 Apache-2.0 [许可证](resources/tessdata/LICENSE) 均随本机版本提供。
- 本地适配了上游 `src/pdfcore/pages.py` 的插入方法，可以直接合并已校验的内存文档。

## 品牌图形

界面使用本次提供的《零一玩家Logo使用规范.zip》中的官方黑白 SVG。官方横版组合用作产品联署，GitHub 主页使用官方黑底白标社区横幅 PNG。产品图形、产品字标和浏览器图标来自选定的 02「双扣」方案。来源为零一玩家品牌包，使用范围遵照随包品牌规范。

## 线上工作室

2026-12-01 增加 HTTPS 反向代理部署、浏览器会话隔离、资源限制及闲置清理，源码发布于 https://github.com/XiaoSiKe/01-print 。线上页面提供对应源码入口，网络服务模式适用 AGPL 第 13 条。上游 NOTICE 中的桌面发行版描述保留作历史来源，不代表本工作室的运行模式。
