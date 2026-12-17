# -*- coding: utf-8 -*-
"""Страничка оплаты CINEMATICA: /pay/<orderid> (см. web.py)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse

import bot  # noqa: E402
import web  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def do_GET(self):
        order = (parse_qs(urlparse(self.path).query).get("order") or [""])[0]
        hold = bot.pay_hold(order) if order else None
        if not hold or not hold.get("params"):
            return self._reply(404, web.GONE)
        self._reply(200, web._page(hold))

    def _reply(self, code, page):
        body = page.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)
