<h1 align="center"><img src="static/brand/huoye-symbol-black.svg" width="36" alt="零一活页双扣图标"> 01-print · 零一活页</h1>

<p align="center">每一页，都有改写的余地。</p>

<p align="center">编辑 PDF 原文与图片，审阅批注、整理页面，转换可编辑 Word 与中英文扫描件。</p>

<p align="center"><a href="https://print.01aiedu.com/">在线使用</a> · <a href="#本机运行">本机运行</a> · <a href="使用说明.md">使用说明</a> · <a href="DEPLOYMENT.md">服务器部署</a></p>

<p align="center"><a href="https://club.01aiedu.com/"><img src="static/brand/01player-banner.png" width="560" alt="零一玩家 / 01PLAYER"></a><br>让一切，从此刻发生！</p>

> [!IMPORTANT]
> 在线版将文件上传至服务器内存处理，关闭文档或闲置 30 分钟后清理，服务重启也会清空。请及时导出结果；敏感文件建议使用本机版，在本机运行时文件不上传服务器。

## 功能

- 修改原有横排文字、字体、字号和颜色，替换独立图片，新增中文文字。
- 跨页查找、高亮、便签，以及标准 PDF 批注的读写和导出。
- 合并、提取、移动、旋转、插入或删除页面，批量添加页码。
- 转换可编辑 Word，提取正文或页图；中英文扫描件支持 OCR。
- 撤销、重做、刷新恢复、深浅主题和窄屏布局。导出副本，保留原始文件。

在线版单个文件最大 20 MB、200 页，Word 与正文每次最多转换 30 页。最多同时保留 4 份临时文档；本机版单个文件最大 100 MB。

## 本机运行

需要 Python 3.10 或以上版本。安装依赖需要联网，安装后日常本机使用可以离线。

```sh
git clone https://github.com/XiaoSiKe/01-print.git
cd 01-print
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

浏览器打开 `http://127.0.0.1:8840`。macOS 也可以双击 `启动工具.command`；Windows 使用 `.venv\Scripts\python.exe`。迁移时请一并复制 `resources/tessdata` 中的 OCR 模型。

## 目录

- `app.py`：本机与在线 HTTP 服务；`editor.py`、`review.py`、`conversions.py`：编辑、审阅和转换。
- `src/pdfcore/`：保留的上游 PDF 引擎；`static/`：网页和正式品牌素材。
- `resources/tessdata/`、`samples/`：OCR 模型与示例；`tests/`：回归验证。
- `deploy/`、`.github/workflows/`：服务器配置、发布脚本和自动检查。

## 验证

```sh
.venv/bin/python -m unittest tests.test_editor tests.test_review tests.test_conversions tests.test_server tests.test_public_server -v
npm ci
npm test
```

浏览器测试需要 Chrome；可用 `CHROME_BIN` 指定浏览器、`PYTHON` 指定 Python 解释器。测试覆盖编辑、撤销重做、批注、整理、OCR、导出文件回读、主题、移动端及预览恢复。线上服务另外验证浏览器会话隔离、Host / Origin 限制、容量、过期清理和转换并发。

## 部署与维护

线上版通过 Nginx HTTPS 反向代理访问，Python 仅监听回环地址；使用独立 systemd 服务、运行用户和资源上限。`main` 测试通过后自动部署并核对上线提交，切换失败时自动回退。配置与操作步骤见 [DEPLOYMENT.md](DEPLOYMENT.md)。

## 来源与许可

基于 [RonnyM82/Open-Source-PDF-Editor](https://github.com/RonnyM82/Open-Source-PDF-Editor/tree/9f0c10dec16b43766bc4a37428c1bd19dae21182) 的 PDF 核心二次开发，保留上游历史与版权声明。网页工作室入口为 `app.py`，引擎位于 `src/pdfcore`。仓库仅保留网页工作室及所需 PDF 引擎；上游 Windows 桌面端可通过上述固定提交追溯。

代码使用 [AGPL-3.0-or-later](LICENSE)。完整来源、OCR 模型与第三方组件说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 和 [NOTICE](NOTICE)。品牌图形与头像遵循各自的使用范围，不因代码开源而授予额外品牌授权。

零一玩家出品 · 零一扬
