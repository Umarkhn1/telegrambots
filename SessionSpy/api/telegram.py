# -*- coding: utf-8 -*-
"""Webhook Telegram: апдейт обрабатывается целиком внутри вызова."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
from http.server import BaseHTTPRequestHandler

from vhelpers import secret_ok  # noqa: E402
import bot  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if not secret_ok(self.headers.get("X-Telegram-Bot-Api-Secret-Token"),
                         "TELEGRAM_WEBHOOK_SECRET"):
            return self._reply(401, "unauthorized")
        size = int(self.headers.get("Content-Length") or 0)
        try:
            update = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return self._reply(400, "bad json")
        try:
            bot.run_update(update)
        except bot.Busy:
            # Telegram повторит доставку — апдейт не потеряется
            return self._reply(503, "busy")
        self._reply(200, "ok")

    def _reply(self, code, text):
        body = text.encode()
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
