"""Tests for debug-drop/server.py: who may send, what is refused, the read key."""
import hashlib
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "debug-drop"))
import server  # noqa: E402

KEY = "a-long-random-read-key"


class DebugDropTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        server.DATA = self.dir
        server.CHAT_URL = "http://chat.invalid"
        server.READ_KEY_SHA256 = hashlib.sha256(KEY.encode()).hexdigest()
        server._logins.clear()
        server._ask_chat = lambda t: "mom@example.com" if t == "good" else None
        self.http = server.http.server.ThreadingHTTPServer(("127.0.0.1", 0), server.Api)
        self.base = "http://127.0.0.1:%d" % self.http.server_address[1]
        threading.Thread(target=self.http.serve_forever, daemon=True).start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()

    def call(self, method, path, body=None, headers=None):
        req = urllib.request.Request(self.base + path, data=body, method=method,
                                     headers=headers or {})
        try:
            # test: calls the local test server.
            # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
            with urllib.request.urlopen(req) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)

    def upload(self, body=b'{"kind": "kevin-texts-debug", "rows": []}', token="good"):
        return self.call("POST", "/api/debug/upload", body,
                         {"Authorization": "Bearer " + token})

    def test_upload_needs_a_kevin_login(self):
        self.assertEqual(self.upload(token="bad")[0], 401)
        self.assertEqual(self.call("POST", "/api/debug/upload", b"{}")[0], 401)
        self.assertEqual(os.listdir(self.dir), [])

    def test_upload_then_read_with_key(self):
        code, out = self.upload(b'{"kind": "kevin-texts-debug", "rows": [1, 2]}')
        self.assertEqual(code, 201)
        name = out["name"]
        self.assertTrue(server.NAME.fullmatch(name))
        self.assertNotIn("mom", name)
        code, out = self.call("GET", "/api/debug/reports", headers={"X-Read-Key": KEY})
        self.assertEqual((code, [r["name"] for r in out["reports"]]), (200, [name]))
        code, out = self.call("GET", "/api/debug/reports/" + name,
                              headers={"X-Read-Key": KEY})
        self.assertEqual(code, 200)
        self.assertEqual(out["report"], {"kind": "kevin-texts-debug", "rows": [1, 2]})
        self.assertEqual(out["from"], "mom@example.com")

    def test_report_names_its_app(self):
        code, out = self.upload(b'{"kind": "kevin-texts-debug", "rows": []}')
        self.assertEqual(code, 201)
        name = out["name"]
        code, out = self.upload(b'{"kind": "kevin-email-debug", "app": "0.1.104", "calls": {"/v1/threads": 3}}')
        self.assertEqual(code, 201)
        code, out = self.call("GET", "/api/debug/reports", headers={"X-Read-Key": KEY})
        apps = {r["name"]: r["app"] for r in out["reports"]}
        self.assertEqual(apps[name], "kevin-texts")
        self.assertIn("kevin-email", apps.values())

    def test_kevin_email_report_with_mail_fields_is_refused(self):
        for body in (b'{"kind": "kevin-email-debug", "subject": "x"}',
                     b'{"kind": "kevin-email-debug", "rows": [{"From": "a@b"}]}',
                     b'{"kind": "kevin-email-debug", "a": {"b": [{"body": "hi"}]}}'):
            code, out = self.upload(body)
            self.assertEqual(code, 400, body)
        self.assertEqual(os.listdir(self.dir), [])
        # Kevin Texts reports are not held to the mail rule.
        self.assertEqual(self.upload(b'{"kind": "kevin-texts-debug", "text": "a log line"}')[0], 201)

    def test_other_spellings_of_mail_fields_are_refused(self):
        for key in ("replyTo", "reply-to", "attachmentName", "fromAddress", "toAddresses",
                    "subjectLine", "bodyText", "htmlBody", "FROM", "Sender_Email"):
            body = json.dumps({"kind": "kevin-email-debug", "rows": [{key: "x"}]}).encode()
            self.assertEqual(self.upload(body)[0], 400, key)
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_report_with_no_known_kind_is_refused(self):
        for body in (b'{"subject": "x"}', b'{"kind": "kevin-mail-debug", "subject": "x"}',
                     b'{"kind": null, "rows": []}'):
            self.assertEqual(self.upload(body)[0], 400, body)
        self.assertEqual(os.listdir(self.dir), [])

    def test_reading_needs_the_key(self):
        self.upload()
        for key in (None, "", "wrong"):
            h = {"X-Read-Key": key} if key is not None else {}
            self.assertEqual(self.call("GET", "/api/debug/reports", headers=h)[0], 403)
        server.READ_KEY_SHA256 = ""
        self.assertEqual(self.call("GET", "/api/debug/reports",
                                   headers={"X-Read-Key": KEY})[0], 403)

    def test_no_path_tricks(self):
        h = {"X-Read-Key": KEY}
        for p in ("/api/debug/reports/../server.py", "/api/debug/reports/%2e%2e",
                  "/api/debug/reports/.x.tmp", "/api/debug/reports/x.json"):
            self.assertEqual(self.call("GET", p, headers=h)[0], 404)

    def test_bad_reports_are_refused(self):
        self.assertEqual(self.upload(b"not json")[0], 400)
        self.assertEqual(self.upload(b"[1, 2]")[0], 400)
        # Refused before the body is read, so the client may see 413 or a
        # closed connection. Either way, nothing is stored.
        try:
            self.assertEqual(self.upload(b" " * (server.MAX_REPORT + 1))[0], 413)
        except (ConnectionError, urllib.error.URLError):
            pass
        self.assertEqual(os.listdir(self.dir), [])

    def test_too_deep_json_leaves_nothing_on_disk(self):
        deep = b"{\"kind\": \"kevin-texts-debug\", \"a\": " + b"[" * 5000 + b"]" * 5000 + b"}"
        for _ in range(3):
            self.assertEqual(self.upload(deep)[0], 400)
        self.assertEqual(os.listdir(self.dir), [])

    def test_old_reports_are_not_shown(self):
        name = self.upload()[1]["name"]
        t = server.time.time() - (server.KEEP_DAYS + 1) * 86400
        os.utime(os.path.join(self.dir, name), (t, t))
        h = {"X-Read-Key": KEY}
        self.assertEqual(self.call("GET", "/api/debug/reports/" + name, headers=h)[0], 404)
        self.assertEqual(self.call("GET", "/api/debug/reports", headers=h)[1],
                         {"reports": []})

    def test_daily_limit(self):
        for _ in range(server.MAX_PER_DAY):
            self.assertEqual(self.upload()[0], 201)
        self.assertEqual(self.upload()[0], 429)

    def test_old_reports_are_deleted(self):
        name = self.upload()[1]["name"]
        old = os.path.join(self.dir, name)
        t = server.time.time() - (server.KEEP_DAYS + 1) * 86400
        os.utime(old, (t, t))
        server.prune()
        self.assertFalse(os.path.exists(old))


if __name__ == "__main__":
    unittest.main()
