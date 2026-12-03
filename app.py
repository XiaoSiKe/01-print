#!/usr/bin/env python3
"""Loopback PDF service, optionally published through an HTTPS reverse proxy."""
import argparse
from concurrent.futures import ProcessPoolExecutor
import errno
import multiprocessing
import json
import mimetypes
import re
import secrets
import threading
import time
import webbrowser
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.parse import parse_qs, quote, unquote, urlsplit

from review import annotate, number_pages, search
from conversions import convert, page_range
from editor import EditError, Editor, demo_pdf
from pdfcore.fontlibrary import FontLibrary

STATIC = Path(__file__).parent / "static"
MAX_UPLOAD = 100 * 1024 ** 2
INSTANCE_FILE = STATIC / "local-instance.json"
API_VERSION = 14
SOURCE_URL = "https://github.com/XiaoSiKe/01-print"
REVISION_FILE = Path(__file__).parent / "REVISION"
PUBLIC_UPLOAD = 20 * 1024 ** 2
PUBLIC_HISTORY = 32 * 1024 ** 2
PUBLIC_DOCUMENTS = 4
SESSION_TTL = 30 * 60


def default_font_dir(public_origin):
    return Path("/var/lib/01-huoye/fonts") if public_origin else Path.home() / ".01-huoye" / "fonts"


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, address, handler, public_origin=None, *, font_dir=None):
        directory = Path(font_dir or default_font_dir(public_origin)).expanduser().resolve()
        if directory.is_relative_to(STATIC.resolve()):
            raise ValueError("原字体库必须位于静态文件目录之外。")
        super().__init__(address, handler)
        self.public_origin = public_origin
        self.font_library = FontLibrary(directory)
        self.documents = {}
        self.owners = {}
        self.last_access = {}
        self.export_slot = threading.Lock()
        # PyMuPDF operations must be sequential. Idle browser connections may run concurrently.
        self.engine_lock = threading.Lock()

    def forget(self, doc_id):
        self.documents.pop(doc_id, None)
        self.owners.pop(doc_id, None)
        self.last_access.pop(doc_id, None)

    def service_actions(self):
        if self.public_origin and self.engine_lock.acquire(blocking=False):
            try:
                now = time.monotonic()
                for doc_id, accessed in list(self.last_access.items()):
                    if now - accessed > SESSION_TTL:
                        self.forget(doc_id)
            finally:
                self.engine_lock.release()


class Handler(BaseHTTPRequestHandler):
    server_version = "LocalPDF/1.0"

    def log_message(self, *_):
        pass

    def send(self, data, mime="application/json; charset=utf-8", status=200, filename=None, note=None):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if getattr(self, "new_session", False):
            self.send_header("Set-Cookie", f"huoye_session={self.session_id}; Path=/; HttpOnly; Secure; SameSite=Strict")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(filename))
        if note:
            self.send_header("X-Export-Note", quote(note))
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.send(json.dumps(value, ensure_ascii=False).encode(), status=status)

    def valid_host(self):
        hosts = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
        if self.server.public_origin:
            hosts.add(urlsplit(self.server.public_origin).netloc)
        return self.headers.get("Host") in hosts

    def prepare_session(self):
        self.session_id = None
        self.new_session = False
        if not self.server.public_origin:
            return
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie["huoye_session"].value if "huoye_session" in cookie else ""
        except Exception:
            token = ""
        if re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
            self.session_id = token
        else:
            self.session_id = secrets.token_urlsafe(32)
            self.new_session = True

    def document(self, query):
        self.doc_id = query.get("doc")
        self.editor = self.server.documents.get(self.doc_id)
        if (self.editor is None or
                self.server.public_origin and self.server.owners.get(self.doc_id) != self.session_id):
            raise EditError("本次编辑已关闭或已过期，请重新打开文件。")
        self.server.last_access[self.doc_id] = time.monotonic()
        return self.editor

    def info(self):
        return {**self.editor.info(), "doc_id": self.doc_id}

    def do_GET(self):
        if urlsplit(self.path).path.startswith("/api/"):
            with self.server.engine_lock:
                self.get()
        else:
            self.get()

    def get(self):
        try:
            if not self.valid_host():
                return self.json({"error": "仅允许从本机访问。"}, 403)
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path.startswith("/api/"):
                self.prepare_session()
            if url.path == "/api/health":
                return self.json({"ok": True, "app": "zero-one-pdf-studio", "api_version": API_VERSION,
                                  "mode": "online" if self.server.public_origin else "local",
                                  "max_upload_mb": 20 if self.server.public_origin else 100,
                                  "session_minutes": 30 if self.server.public_origin else None,
                                  "source": SOURCE_URL,
                                  "revision": REVISION_FILE.read_text().strip() if REVISION_FILE.is_file() else None})
            if url.path.startswith("/api/"):
                editor = self.document(query)
                if url.path == "/api/info":
                    return self.json(self.info())
                if url.path == "/api/page":
                    index = editor.page_number(query.get("page", 0))
                    return self.json(editor.page_info(index))
                if url.path == "/api/preview":
                    index = editor.page_number(query.get("page", 0))
                    if not query.get("thumb") and "v" in query:
                        editor.check_revision({"revision": int(query["v"])})
                    scale = .22 if query.get("thumb") else 1.6
                    return self.send(editor.render(index, scale), "image/png")
                if url.path == "/api/export":
                    if "revision" in query:
                        editor.check_revision({"revision": int(query["revision"])})
                    return self.send(editor.data, "application/pdf", filename=Path(editor.name).stem + "-已编辑.pdf")
                return self.json({"error": "接口不存在。"}, 404)
            relative = unquote(url.path).lstrip("/") or "index.html"
            path = (STATIC / relative).resolve()
            if (not path.is_relative_to(STATIC.resolve()) or not path.is_file() or
                    self.server.public_origin and path == INSTANCE_FILE.resolve()):
                return self.json({"error": "页面不存在。"}, 404)
            mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            self.send(path.read_bytes(), mime)
        except ValueError as exc:
            self.json({"error": str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.json({"error": "处理失败，请重试或换一个 PDF。"}, 500)

    def do_POST(self):
        try:
            if not self.valid_host() or self.headers.get("X-Editor-Request") != "1":
                return self.json({"error": "不允许的请求来源。"}, 403)
            origin = self.headers.get("Origin")
            origins = {f"http://127.0.0.1:{self.server.server_port}", f"http://localhost:{self.server.server_port}"}
            if self.server.public_origin:
                origins.add(self.server.public_origin)
            if origin and origin not in origins:
                return self.json({"error": "不允许的请求来源。"}, 403)
            self.prepare_session()
            length = int(self.headers.get("Content-Length", "0"))
            limit = PUBLIC_UPLOAD if self.server.public_origin else MAX_UPLOAD
            if length < 0 or length > limit:
                return self.json({"error": f"单个文件不能超过 {limit // 1024 ** 2} MB。"}, 413)
            body = self.rfile.read(length)
            if len(body) != length:
                return self.json({"error": "文件上传不完整，请重新打开。"}, 400)
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/convert":
                payload = self.read_json(body)
                with self.server.engine_lock:
                    editor = self.document(query)
                    editor.check_revision(payload)
                    if (self.server.public_origin and payload.get("format") in {"word", "text"} and
                            len(page_range(payload.get("range", "all"), editor.count)) > 30):
                        raise EditError("在线版每次最多转换 30 页，请分批导出。")
                    data, name = editor.data, editor.name
                # OCR/layout can take minutes. A separate process works on exactly
                # this snapshot while other tabs can keep editing with PyMuPDF.
                if not self.server.export_slot.acquire(blocking=not bool(self.server.public_origin)):
                    return self.json({"error": "当前有文档正在转换，请稍后再试。"}, 503)
                try:
                    with ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn")) as worker:
                        exported = worker.submit(convert, data, name, payload).result()
                finally:
                    self.server.export_slot.release()
                return self.send(exported.data, exported.mime, filename=exported.name, note=exported.note)
            with self.server.engine_lock:
                self.edit(url, query, body)
        except (EditError, json.JSONDecodeError, ValueError) as exc:
            self.json({"error": str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception:
            self.json({"error": "本次操作未完成，请重试或检查 PDF 文件。"}, 500)

    @staticmethod
    def read_json(body):
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            raise EditError("请求格式无效。")
        return payload

    def edit(self, url, query, body):
        if url.path in {"/api/open", "/api/demo"}:
            if self.server.public_origin and len(self.server.documents) >= PUBLIC_DOCUMENTS:
                return self.json({"error": "在线工作室暂时已满，请稍后重试，或下载源码在本机使用。"}, 503)
            data = demo_pdf() if url.path.endswith("demo") else body
            name = "形态研究.pdf" if url.path.endswith("demo") else query.get("name", "文档.pdf")
            editor = Editor(data, Path(name).name[:180], font_library=self.server.font_library)
            if self.server.public_origin:
                if editor.count > 200:
                    raise EditError("在线版单份文档最多 200 页，请先提取需要的页面。")
                editor.history_limit = PUBLIC_HISTORY
                editor.result_limit = PUBLIC_HISTORY
                editor.page_limit = 200
            self.doc_id = secrets.token_urlsafe(18)
            self.editor = editor
            self.server.documents[self.doc_id] = editor
            self.server.owners[self.doc_id] = self.session_id
            self.server.last_access[self.doc_id] = time.monotonic()
            previous = query.get("doc")
            if not self.server.public_origin or self.server.owners.get(previous) == self.session_id:
                self.server.forget(previous)
            return self.json(self.info())
        editor = self.document(query)
        result = {}
        if url.path == "/api/merge":
            query["revision"] = int(query.get("revision", -1))
            result = editor.merge_pdf(query, body)
        elif url.path == "/api/image":
            query["revision"] = int(query.get("revision", -1))
            editor.replace_image(query, body)
        elif url.path == "/api/font":
            if self.server.public_origin:
                raise EditError("导入原字体可在本机版使用。")
            query["revision"] = int(query.get("revision", -1))
            editor.import_font(query, body)
        else:
            payload = self.read_json(body)
            editor.check_revision(payload)
            if url.path == "/api/search":
                return self.json(search(editor, payload))
            elif url.path == "/api/annotation":
                result = annotate(editor, payload)
            elif url.path == "/api/number-pages":
                result = number_pages(editor, payload)
            elif url.path == "/api/text":
                result = editor.edit_text(payload)
            elif url.path == "/api/page-action":
                result = editor.change_page(payload)
            elif url.path == "/api/add-text":
                editor.add_text(payload)
            elif url.path in {"/api/undo", "/api/redo"}:
                editor.undo(redo=url.path.endswith("redo"))
            elif url.path == "/api/close":
                self.server.forget(self.doc_id)
                return self.json({"closed": True})
            else:
                return self.json({"error": "接口不存在。"}, 404)
        self.json({**self.info(), **result})


def stored_port():
    try:
        value = json.loads(INSTANCE_FILE.read_text())["port"]
        return value if type(value) is int and 0 < value <= 65535 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def compatible_service(port):
    if not port:
        return False
    try:
        with urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as response:
            health = json.loads(response.read(512))
        return health.get("app") == "zero-one-pdf-studio" and health.get("api_version") == API_VERSION
    except (OSError, ValueError, AttributeError):
        return False


def main():
    parser = argparse.ArgumentParser(description="免费的本地 PDF 编辑器")
    parser.add_argument("--port", type=int, default=8840)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--public-origin", help="HTTPS origin served by a trusted loopback reverse proxy")
    parser.add_argument("--font-dir", type=Path, help="Private directory of fonts authorized for this service")
    args = parser.parse_args()
    if args.font_dir and args.font_dir.expanduser().resolve().is_relative_to(STATIC.resolve()):
        parser.error("--font-dir 必须位于静态文件目录之外")
    if args.public_origin:
        origin = urlsplit(args.public_origin)
        if (origin.scheme != "https" or not origin.hostname or origin.username or origin.password or
                origin.path or origin.query or origin.fragment):
            parser.error("--public-origin 须为不带路径的 HTTPS 站点地址")
    default = args.port == 8840 and not args.public_origin and args.font_dir is None
    candidates = (stored_port(), args.port) if default else (args.port,)
    for port in candidates:
        if not args.public_origin and args.font_dir is None and compatible_service(port):
            url = f"http://127.0.0.1:{port}"
            print(f"零一活页已在运行：{url}", flush=True)
            if not args.no_browser:
                webbrowser.open(url)
            return
    ports = (args.port,) if args.public_origin else (*range(8840, 8849), 0) if default else (args.port, 0)
    for port in ports:
        try:
            server = LocalServer(("127.0.0.1", port), Handler, args.public_origin, font_dir=args.font_dir)
            break
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE or port == 0:
                raise
    url = f"http://127.0.0.1:{server.server_port}"
    if default:
        INSTANCE_FILE.write_text(json.dumps({"port": server.server_port}))
    print(f"零一活页已启动：{url}", flush=True)
    print("在线模式：文件在服务器内存中处理，闲置 30 分钟后清理。" if args.public_origin else
          "文件仅在本机内存中处理。关闭这个终端或按 Control+C 退出。", flush=True)
    if not args.no_browser:
        threading.Timer(.5, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if default and stored_port() == server.server_port:
            INSTANCE_FILE.unlink(missing_ok=True)
        server.documents.clear()
        server.server_close()


if __name__ == "__main__":
    main()
