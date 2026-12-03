import json
import subprocess
import sys
import unittest
from io import BytesIO
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pymupdf as fitz
from app import API_VERSION, compatible_service


class ServiceVersionTests(unittest.TestCase):
    def test_launcher_does_not_reuse_service_without_whole_line_font_matching(self):
        for version in (13, API_VERSION):
            with self.subTest(version=version), patch("app.urlopen", return_value=BytesIO(
                    json.dumps({"app": "zero-one-pdf-studio", "api_version": version}).encode())):
                self.assertEqual(compatible_service(8840), version == API_VERSION)


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.process = subprocess.Popen([sys.executable, "app.py", "--port", "0", "--no-browser"],
                                       cwd=Path(__file__).parents[1], stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True)
        line = cls.process.stdout.readline()
        cls.url = "http://" + line.split("http://", 1)[1].strip()

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.wait(timeout=5)
        cls.process.stdout.close()

    def request(self, route, body=None, params=None, raw=False, headers=None):
        url = self.url + route
        if params:
            url += "?" + urllib.parse.urlencode(params)
        data = body if raw else json.dumps(body).encode() if body is not None else None
        request_headers = {"X-Editor-Request": "1", **(headers or {})}
        req = urllib.request.Request(url, data=data, headers=request_headers)
        try:
            response = urllib.request.urlopen(req, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            content = response.read()
            result = json.loads(content) if response.headers.get_content_type() == "application/json" else content
            return response.status, result

    def test_browser_api_round_trip_and_undo(self):
        status, info = self.request("/api/demo", {})
        self.assertEqual(status, 200)
        query = {"doc": info["doc_id"], "page": 0}
        _, original = self.request("/api/export", params=query)
        _, page = self.request("/api/page", params=query)
        item = next(o for o in page["objects"] if o["kind"] == "text" and "会议时间" in o["text"])
        status, result = self.request("/api/text", {"page": 0, "revision": 0, "id": item["id"], "text": "会议时间：明天"}, query)
        self.assertEqual(status, 200)
        self.assertTrue(result["can_undo"])
        status, data = self.request("/api/export", params=query)
        self.assertEqual(status, 200)
        with fitz.open(stream=data, filetype="pdf") as doc:
            self.assertIn("会议时间：明天", doc[0].get_text())
            self.assertNotIn("2026 年 12 月 01 日", doc[0].get_text())
        self.request("/api/undo", {"revision": result["revision"]}, query)
        self.assertEqual(self.request("/api/export", params=query)[1], original)

    def test_preview_and_export_cannot_mix_two_revisions(self):
        _, info = self.request("/api/demo", {})
        query = {"doc": info["doc_id"]}
        self.request("/api/page-action", {"revision":0, "page":0, "action":"rotate"}, query)
        for route, key in (("/api/preview", "v"), ("/api/export", "revision")):
            with self.subTest(route=route):
                status, result = self.request(route, params={**query, key:0})
                self.assertEqual(status, 400)
                self.assertIn("已经更新", result["error"])
                self.assertEqual(self.request(route, params={**query, key:1})[0], 200)

    def test_invalid_upload_preserves_open_document(self):
        _, info = self.request("/api/demo", {})
        status, _ = self.request("/api/open", b"broken", {"name": "坏文件.pdf"}, raw=True)
        self.assertEqual(status, 400)
        self.assertEqual(self.request("/api/page", params={"doc": info["doc_id"], "page": 0})[0], 200)

    def test_image_endpoint_exports_replaced_bitmap(self):
        _, info = self.request("/api/demo", {})
        query = {"doc": info["doc_id"], "page": 0}
        _, page = self.request("/api/page", params=query)
        item = next(o for o in page["objects"] if o["kind"] == "image")
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 50, 30), False)
        pix.clear_with(200)
        status, _ = self.request("/api/image", pix.tobytes("png"), {**query, "id": item["id"], "revision": 0}, raw=True)
        self.assertEqual(status, 200)
        _, data = self.request("/api/export", params=query)
        with fitz.open(stream=data, filetype="pdf") as doc:
            self.assertEqual(doc[0].get_image_info()[0]["width"], 50)

    def test_tabs_keep_independent_documents_and_close_individually(self):
        _, first = self.request("/api/demo", {})
        _, second = self.request("/api/demo", {})
        one = {"doc": first["doc_id"]}
        two = {"doc": second["doc_id"]}
        status, changed = self.request("/api/page-action", {"page": 0, "action": "insert", "revision": 0}, one)
        self.assertEqual(status, 200)
        self.assertEqual(changed["page_count"], 3)
        self.assertEqual(self.request("/api/info", params=two)[1]["page_count"], 2)
        self.assertEqual(self.request("/api/close", {"revision": 0}, two)[0], 200)
        self.assertEqual(self.request("/api/info", params=two)[0], 400)
        self.assertEqual(self.request("/api/info", params=one)[0], 200)
        self.request("/api/demo", {}, one)
        self.assertEqual(self.request("/api/info", params=one)[0], 400)

    def test_conversion_error_and_stale_merge_preserve_active_document(self):
        _, info = self.request("/api/demo", {})
        query = {"doc": info["doc_id"]}
        status, error = self.request("/api/convert", {"format": "word", "range": "3", "revision": 0}, query)
        self.assertEqual(status, 400)
        self.assertIn("页码", error["error"])
        status, _ = self.request("/api/merge", b"invalid", {**query, "page": 0, "revision": 12}, raw=True)
        self.assertEqual(status, 400)
        _, restored = self.request("/api/info", params=query)
        self.assertEqual(restored["revision"], 0)
        self.assertEqual(restored["page_count"], 2)

    def test_rejects_cross_origin_missing_token_and_stale_document(self):
        self.assertEqual(self.request("/api/demo", {}, headers={"Origin": "https://example.org"})[0], 403)
        req = urllib.request.Request(self.url + "/api/demo", data=b"{}")
        with self.assertRaises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(req)
        self.assertEqual(error.exception.code, 403)
        self.assertEqual(self.request("/api/page", params={"doc": "stale", "page": 0})[0], 400)
        self.assertEqual(self.request("/%2e%2e/editor.py")[0], 404)


if __name__ == "__main__":
    unittest.main()
