# -*- coding: utf-8 -*-
"""API визуального редактора текстов. Доступ — только владельцу бота,
по подписи initData мини-приложения Telegram."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json  # noqa: E402
from http.server import BaseHTTPRequestHandler  # noqa: E402

from vhelpers import telegram_user  # noqa: E402
import bot  # noqa: E402
import texts  # noqa: E402


class handler(BaseHTTPRequestHandler):
    def _owner(self):
        user = telegram_user(self.headers.get("X-Telegram-Init-Data"), bot.TOKEN)
        if not user or not bot.is_owner(user.get("id")):
            self._json(403, {"error": "Редактор доступен только владельцу бота"})
            return None
        return user

    def do_GET(self):
        if not self._owner():
            return
        bot.load_texts()
        self._json(200, {"items": texts.catalog()})

    def do_POST(self):
        user = self._owner()
        if not user:
            return
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
        except ValueError:
            return self._json(400, {"error": "Плохой запрос"})
        key, action = body.get("key"), body.get("action")
        if key not in texts.DEFAULTS:
            return self._json(400, {"error": "Нет такого блока"})
        bot.load_texts()
        text = body.get("text")
        if action in ("save", "send"):
            err = texts.validate(key, text or "")
            if err:
                return self._json(400, {"error": err})
        if action == "send":
            ok = bot.send_text_sample(user["id"], key, text)
            return self._json(200 if ok else 502, {"ok": ok} if ok else
                              {"error": "Telegram не принял сообщение"})
        if action == "save":
            if text == texts.DEFAULTS[key]:
                texts.OVERRIDES.pop(key, None)
            else:
                texts.OVERRIDES[key] = text
        elif action == "reset":
            texts.OVERRIDES.pop(key, None)
        else:
            return self._json(400, {"error": "Неизвестное действие"})
        bot.save_texts()
        self._json(200, {"items": texts.catalog()})

    def _json(self, code, data):
        out = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(out)
