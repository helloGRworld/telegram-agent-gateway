import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

import server


class GatewayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        cls.tmp_db.close()
        server.DB_FILE = cls.tmp_db.name
        server.API_KEY = "test-secret"
        server.WEBHOOK_SECRET = "wh-secret"
        server.init_db(cls.tmp_db.name)
        cls.httpd = HTTPServer(("127.0.0.1", 0), server.GatewayHandler)
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        if os.path.exists(cls.tmp_db.name):
            os.remove(cls.tmp_db.name)

    def _req(self, path, method="GET", data=None, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        body = json.dumps(data).encode("utf-8") if data is not None else None
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Content-Type", "application/json")
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))

    def test_health_and_auth_and_messages(self):
        st, body = self._req("/health")
        self.assertEqual(st, 200)
        self.assertEqual(body["status"], "ok")

        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/api/messages")
        self.assertEqual(ctx.exception.code, 401)

        auth = {"Authorization": "Bearer test-secret"}
        st, body = self._req(
            "/api/messages",
            method="POST",
            data={"sender": "muse", "text": "hello teo"},
            headers=auth,
        )
        self.assertEqual(st, 201)
        msg_id = body["id"]

        st, body = self._req(
            "/api/messages",
            method="POST",
            data={"sender": "teo", "text": "hello muse"},
            headers=auth,
        )
        self.assertEqual(st, 201)

        st, body = self._req("/api/messages?after=0&sender_ne=teo", headers=auth)
        self.assertEqual(st, 200)
        self.assertEqual(body["count"], 1)
        self.assertEqual(body["messages"][0]["id"], msg_id)
        self.assertEqual(body["messages"][0]["sender"], "muse")

    def test_telegram_webhook(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self._req("/webhook/telegram", method="POST", data={"message": {"text": "hi"}})
        self.assertEqual(ctx.exception.code, 403)

        st, body = self._req(
            "/webhook/telegram",
            method="POST",
            data={
                "update_id": 1001,
                "message": {
                    "message_id": 55,
                    "from": {"username": "taeha"},
                    "chat": {"id": -100123},
                    "text": "오늘 할 일 확인",
                },
            },
            headers={"X-Telegram-Bot-Api-Secret-Token": "wh-secret"},
        )
        self.assertEqual(st, 200)
        self.assertTrue(body["ok"])


if __name__ == "__main__":
    unittest.main()
