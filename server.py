#!/usr/bin/env python3
"""
Telegram Agent Gateway
----------------------
Single-file lightweight HTTP & SQLite gateway for multi-agent collaboration via Telegram.
Uses Python standard library only (zero external dependencies).

Endpoints:
  GET  /health                   - Health check
  POST /api/messages             - Store a message from an agent or external source
  GET  /api/messages             - Poll messages (query: after=<id>, sender_ne=<name>, limit=<n>)
  POST /api/telegram/send        - Send a message to Telegram group/chat via Bot API & record it
  POST /webhook/telegram         - Webhook endpoint for Telegram Bot updates
"""

import argparse
import json
import logging
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import HTTPServer, BaseHTTPRequestHandler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("telegram-gateway")

DB_FILE = os.environ.get("GATEWAY_DB_FILE", "gateway.db")
API_KEY = os.environ.get("GATEWAY_API_KEY", "")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
WEBHOOK_SECRET = os.environ.get("TELEGRAM_WEBHOOK_SECRET", "")


def init_db(db_path: str):
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender TEXT NOT NULL,
                channel TEXT NOT NULL DEFAULT 'telegram',
                text TEXT NOT NULL,
                metadata TEXT DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_id ON messages(id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_sender ON messages(sender)")
        conn.commit()


def save_message(sender: str, text: str, channel: str = "telegram", metadata: dict = None, db_path: str = None) -> int:
    db_path = db_path or DB_FILE
    meta_str = json.dumps(metadata or {}, ensure_ascii=False)
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO messages (sender, channel, text, metadata) VALUES (?, ?, ?, ?)",
            (sender, channel, text, meta_str),
        )
        conn.commit()
        return cursor.lastrowid


def query_messages(after_id: int = 0, sender_ne: str = None, limit: int = 50, db_path: str = None) -> list:
    db_path = db_path or DB_FILE
    query = "SELECT id, sender, channel, text, metadata, created_at FROM messages WHERE id > ?"
    params = [after_id]
    if sender_ne:
        query += " AND sender != ?"
        params.append(sender_ne)
    query += " ORDER BY id ASC LIMIT ?"
    params.append(limit)

    results = []
    with sqlite3.connect(db_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        for row in cursor.execute(query, params):
            meta = {}
            if row["metadata"]:
                try:
                    meta = json.loads(row["metadata"])
                except Exception:
                    meta = {}
            results.append({
                "id": row["id"],
                "sender": row["sender"],
                "channel": row["channel"],
                "text": row["text"],
                "metadata": meta,
                "created_at": row["created_at"],
            })
    return results


def send_telegram_message(token: str, chat_id: str, text: str) -> dict:
    if not token or not chat_id:
        raise ValueError("TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be configured")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }).encode("utf-8")

    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


class GatewayHandler(BaseHTTPRequestHandler):
    def _send_json(self, status: int, data: dict):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _check_auth(self) -> bool:
        if not API_KEY:
            return True
        auth = self.headers.get("Authorization", "")
        if auth.startswith("Bearer "):
            return auth[7:].strip() == API_KEY
        return False

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization, X-Telegram-Bot-Api-Secret-Token")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/health" or path == "":
            return self._send_json(200, {
                "status": "ok",
                "service": "telegram-agent-gateway",
                "time": time.time(),
            })

        if path == "/api/messages":
            if not self._check_auth():
                return self._send_json(401, {"error": "unauthorized"})
            after_id = int(qs.get("after", ["0"])[0])
            sender_ne = qs.get("sender_ne", [None])[0]
            limit = min(int(qs.get("limit", ["50"])[0]), 100)
            msgs = query_messages(after_id=after_id, sender_ne=sender_ne, limit=limit)
            last_id = msgs[-1]["id"] if msgs else after_id
            return self._send_json(200, {
                "messages": msgs,
                "count": len(msgs),
                "last_id": last_id,
            })

        return self._send_json(404, {"error": "not found"})

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")
        content_len = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_len) if content_len > 0 else b"{}"

        try:
            data = json.loads(body.decode("utf-8")) if body else {}
        except Exception:
            return self._send_json(400, {"error": "invalid json body"})

        if path == "/api/messages":
            if not self._check_auth():
                return self._send_json(401, {"error": "unauthorized"})
            sender = data.get("sender")
            text = data.get("text")
            if not sender or not text:
                return self._send_json(400, {"error": "sender and text are required"})
            channel = data.get("channel", "telegram")
            meta = data.get("metadata", {})
            msg_id = save_message(sender=sender, text=text, channel=channel, metadata=meta)
            logger.info("Message saved: #%d from [%s]", msg_id, sender)
            return self._send_json(201, {"ok": True, "id": msg_id})

        if path == "/api/telegram/send":
            if not self._check_auth():
                return self._send_json(401, {"error": "unauthorized"})
            text = data.get("text")
            sender = data.get("sender", "agent")
            if not text:
                return self._send_json(400, {"error": "text is required"})
            token = data.get("token") or TELEGRAM_BOT_TOKEN
            chat_id = data.get("chat_id") or TELEGRAM_CHAT_ID

            telegram_res = None
            if token and chat_id:
                try:
                    telegram_res = send_telegram_message(token, str(chat_id), text)
                except Exception as e:
                    logger.error("Failed to send telegram message: %s", e)
                    return self._send_json(502, {"error": f"telegram api error: {e}"})

            msg_id = save_message(
                sender=sender,
                text=text,
                channel="telegram",
                metadata={"telegram_result": telegram_res},
            )
            return self._send_json(200, {"ok": True, "id": msg_id, "telegram": telegram_res})

        if path == "/webhook/telegram":
            if WEBHOOK_SECRET:
                secret_header = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
                if secret_header != WEBHOOK_SECRET:
                    return self._send_json(403, {"error": "invalid webhook secret"})

            # Handle incoming telegram update
            msg = data.get("message") or data.get("channel_post") or {}
            text = msg.get("text", "")
            from_user = msg.get("from", {})
            sender = from_user.get("username") or from_user.get("first_name") or "telegram_user"
            chat = msg.get("chat", {})
            chat_id = chat.get("id")

            if text:
                msg_id = save_message(
                    sender=sender,
                    text=text,
                    channel="telegram",
                    metadata={
                        "chat_id": chat_id,
                        "message_id": msg.get("message_id"),
                        "raw_update_id": data.get("update_id"),
                    },
                )
                logger.info("Telegram update saved: #%d from [%s] in chat %s", msg_id, sender, chat_id)
                return self._send_json(200, {"ok": True, "saved_id": msg_id})

            return self._send_json(200, {"ok": True, "ignored": "no text in update"})

        return self._send_json(404, {"error": "not found"})


def main():
    global DB_FILE
    parser = argparse.ArgumentParser(description="Telegram Agent Gateway")
    parser.add_argument("--host", default=os.environ.get("GATEWAY_HOST", "0.0.0.0"), help="Host to bind")
    parser.add_argument("--port", type=int, default=int(os.environ.get("GATEWAY_PORT", "8080")), help="Port to bind")
    parser.add_argument("--db", default=DB_FILE, help="SQLite DB path")
    args = parser.parse_args()

    DB_FILE = args.db
    init_db(args.db)
    server_address = (args.host, args.port)
    httpd = HTTPServer(server_address, GatewayHandler)
    logger.info("Telegram Agent Gateway running on http://%s:%d (db: %s)", args.host, args.port, args.db)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("Shutting down gateway...")
        httpd.server_close()


if __name__ == "__main__":
    main()
