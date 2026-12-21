# -*- coding: utf-8 -*-
"""API телефона-будильника.

  POST /api/device?op=pair  {"code": "123456", "name": "Pixel 8"} -> {"token", "seq"}
  GET  /api/device?op=sync&after=<seq>[&beat=1]   (Bearer токен) -> события и брони
  POST /api/device?op=act   {"action": "paid|release|again", "sub": "5"} (Bearer)
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json  # noqa: E402
from http.server import BaseHTTPRequestHandler  # noqa: E402
from urllib.parse import parse_qs, urlparse  # noqa: E402

import bot  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def _q(self):
        return {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}

    def _token(self):
        auth = self.headers.get("Authorization") or ""
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    def _body(self):
        try:
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return None

    def do_GET(self):
        q = self._q()
        if q.get("op") != "sync":
            return self._json(404, {"error": "нет такого запроса"})
        try:
            after = int(q.get("after") or 0)
        except ValueError:
            after = 0
        box = bot.phone_box(self._token(), after, beat=q.get("beat") == "1")
        if box is None:
            return self._json(403, {"error": "телефон не привязан"})
        self._json(200, box)

    def do_POST(self):
        q, body = self._q(), self._body()
        if body is None:
            return self._json(400, {"error": "плохой запрос"})
        if q.get("op") == "pair":
            bot.load_texts()
            res = bot.phone_pair(body.get("code"), str(body.get("name") or "")[:40])
            if not res:
                return self._json(403, {"error": "код не подошёл или устарел — отправьте боту /phone"})
            return self._json(200, res)
        if q.get("op") == "act":
            try:
                code, msg = bot.phone_act(self._token(), body.get("action"), body.get("sub"))
            except bot.Busy:
                code, msg = 503, "бот занят, попробуйте ещё раз"
            return self._json(code, {"ok": code == 200, "message": msg})
        self._json(404, {"error": "нет такого запроса"})

    def _json(self, code, data):
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)
