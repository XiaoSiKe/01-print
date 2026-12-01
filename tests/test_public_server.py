import http.client
from http.cookies import SimpleCookie
import json
import threading
import time
import unittest

import pymupdf as fitz

from app import Handler, LocalServer, PUBLIC_DOCUMENTS, SESSION_TTL
from editor import Editor, EditError, demo_pdf


class PublicServerTests(unittest.TestCase):
    def setUp(self):
        self.server = LocalServer(("127.0.0.1", 0), Handler, "https://print.01aiedu.com")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.cookie = ""

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def request(self, path, body=None, cookie=None, origin="https://print.01aiedu.com", host="print.01aiedu.com"):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Host": host, "Cookie": self.cookie if cookie is None else cookie}
        if body is not None:
            headers.update({"X-Editor-Request": "1", "Origin": origin, "Content-Type": "application/json"})
        conn.request("POST" if body is not None else "GET", path,
                     json.dumps(body).encode() if body is not None else None, headers)
        response = conn.getresponse()
        raw = response.read()
        cookies = response.getheader("Set-Cookie")
        if cookies:
            self.cookie = cookies.split(";", 1)[0]
        data = json.loads(raw) if response.getheader("Content-Type", "").startswith("application/json") else raw
        result = response.status, data, cookies
        conn.close()
        return result

    def test_online_mode_host_origin_and_secure_cookie(self):
        status, health, cookie = self.request("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["mode"], "online")
        self.assertEqual(health["max_upload_mb"], 20)
        parsed = SimpleCookie(cookie)["huoye_session"]
        self.assertTrue(parsed["httponly"] and parsed["secure"])
        self.assertEqual(parsed["samesite"], "Strict")
        self.assertEqual(self.request("/api/demo", {}, origin="https://evil.example")[0], 403)
        self.assertEqual(self.request("/api/health", host="evil.example")[0], 403)
        self.assertEqual(self.request("/local-instance.json")[0], 404)

    def test_documents_remain_private_even_when_another_browser_knows_id(self):
        _, first, _ = self.request("/api/demo", {})
        owner = self.cookie
        path = "?doc=" + first["doc_id"]
        for endpoint in ("/api/info", "/api/preview", "/api/export"):
            self.assertEqual(self.request(endpoint + path, cookie="")[0], 400)
        self.assertEqual(self.request("/api/close" + path, {"revision": 0}, cookie="")[0], 400)
        self.assertEqual(self.request("/api/demo" + path, {}, cookie="")[0], 200)
        self.assertEqual(self.request("/api/info" + path, cookie=owner)[0], 200)
        self.assertEqual(self.request("/api/close" + path, {"revision": 0}, cookie=owner)[0], 200)

    def test_session_capacity_and_idle_cleanup(self):
        ids = [self.request("/api/demo", {})[1]["doc_id"] for _ in range(PUBLIC_DOCUMENTS)]
        self.assertEqual(self.request("/api/demo", {})[0], 503)
        with self.server.engine_lock:
            self.server.last_access[ids[0]] = time.monotonic() - SESSION_TTL - 1
        self.server.service_actions()
        self.assertNotIn(ids[0], self.server.documents)
        self.assertNotIn(ids[0], self.server.owners)
        self.assertEqual(self.request("/api/demo", {})[0], 200)

    def test_conversion_busy_does_not_block_or_close_editor(self):
        _, doc, _ = self.request("/api/demo", {})
        path = "?doc=" + doc["doc_id"]
        self.server.export_slot.acquire()
        try:
            status, data, _ = self.request("/api/convert" + path, {"revision": 0, "format": "word", "range": "all"})
            self.assertEqual(status, 503)
            self.assertIn("稍后", data["error"])
            self.assertEqual(self.request("/api/info" + path)[0], 200)
        finally:
            self.server.export_slot.release()

    def test_history_limit_rejects_oversized_changes_without_losing_original(self):
        editor = Editor(demo_pdf())
        original = editor.data
        editor.result_limit = 1
        with fitz.open(stream=original) as pdf, self.assertRaises(EditError):
            editor.commit(pdf)
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.revision, 0)

    def test_page_limit_rejects_merge_or_insert_without_losing_original(self):
        editor = Editor(demo_pdf())
        original = editor.data
        editor.page_limit = 2
        with self.assertRaises(EditError):
            editor.change_page({"page": 0, "action": "insert", "revision": 0})
        self.assertEqual(editor.data, original)
        self.assertEqual(editor.count, 2)
        self.assertEqual(editor.revision, 0)


if __name__ == "__main__":
    unittest.main()
