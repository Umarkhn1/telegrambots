# -*- coding: utf-8 -*-
"""Общее для функций Vercel (api/*.py)."""
import hmac
import os


def secret_ok(got, env_name):
    want = os.environ.get(env_name, "")
    return bool(want) and hmac.compare_digest((got or "").encode(), want.encode())


def telegram_user(init_data, bot_token, max_age=24 * 3600):
    """Пользователь из initData мини-приложения, если подпись Telegram верна."""
    import hashlib
    import json
    import time
    from urllib.parse import parse_qsl

    if not init_data or not bot_token:
        return None
    pairs = dict(parse_qsl(init_data, keep_blank_values=True))
    got = pairs.pop("hash", "")
    check = "\n".join("%s=%s" % kv for kv in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    want = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(got, want):
        return None
    try:
        if time.time() - int(pairs.get("auth_date", "0")) > max_age:
            return None
        return json.loads(pairs.get("user") or "null")
    except ValueError:
        return None
