# -*- coding: utf-8 -*-
"""Ежеминутная проверка: брони и новые сеансы. Зовёт её только api/tick.js."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from http.server import BaseHTTPRequestHandler

from vhelpers import secret_ok  # noqa: E402
import bot  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_POST(self):
        auth = (self.headers.get("Authorization") or "").replace("Bearer ", "", 1)
        if not secret_ok(auth, "WORK_SECRET"):
            return self._reply(401, "unauthorized")
        self._reply(200, bot.run_tick())

    def _reply(self, code, text):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
