# -*- coding: utf-8 -*-
"""Телеграм-бот уведомлений о киносеансах — cinematica.uz + gtickets.uz.

Путь пользователя: раздел (сегодня / скоро) → фильм → площадка →
сеансы → подписка на дату, которой ещё нет в расписании.

Автобронь работает только в CINEMATICA: gtickets схему зала наружу не
отдаёт, выбрать конкретные места там нечем.
"""

import hashlib
import hmac
import html
import json
import os
import random
import re
import secrets
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import requests

import catalog as cat
import texts
from texts import T
import cinematica as cm
import gtickets as gt
import web

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------------ настройки

def load_env():
    path = os.path.join(HERE, ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_env()

TOKEN = os.environ.get("BOT_TOKEN", "").strip()
# Владелец: только его команды бот выполняет, только ему доступна автобронь
OWNER_ID = int(os.environ.get("OWNER_ID", "") or 743813399)
POLL_SECONDS = int(os.environ.get("POLL_SECONDS", "90"))
REMIND_SECONDS = int(os.environ.get("REMIND_SECONDS", "3600"))
MAX_REMINDERS = int(os.environ.get("MAX_REMINDERS", "12"))
HOLD_SECONDS = int(os.environ.get("HOLD_SECONDS", "600"))
DAYS_AHEAD = int(os.environ.get("DAYS_AHEAD", "21"))
BOOK_PHONE = os.environ.get("BOOK_PHONE", "").strip()
BOOK_EMAIL = os.environ.get("BOOK_EMAIL", "").strip()

# Страничка оплаты для CINEMATICA: их сайт открывает кассу не ссылкой,
# а отправкой формы, поэтому бот показывает свою страницу с этой формой.
# PUBLIC_URL — адрес, по которому она видна снаружи (домен сервера или
# туннель). Пусто — кнопка ведёт прямо в Payme, что работает не всегда.
WEB_PORT = int(os.environ.get("WEB_PORT", "8099"))
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").strip().rstrip("/")
CM_LOGIN = os.environ.get("CM_LOGIN", "").strip()
CM_PASSWORD = os.environ.get("CM_PASSWORD", "").strip()
# На Render файловая система стирается при каждом деплое, поэтому память
# бота выносится на подключённый диск: STATE_DIR=/var/data
STATE_DIR = os.environ.get("STATE_DIR", "").strip() or HERE
if not os.path.isdir(STATE_DIR):
    os.makedirs(STATE_DIR, exist_ok=True)
STATE_PATH = os.path.join(STATE_DIR, "state.json")
MEDIA = os.path.join(HERE, "media")

# На Vercel процесс не живёт постоянно: память бота лежит в Upstash Redis,
# а каждый вызов функции берёт замок, читает состояние и пишет его обратно.
KV_URL = (os.environ.get("KV_REST_API_URL")
          or os.environ.get("UPSTASH_REDIS_REST_URL") or "").strip().rstrip("/")
KV_TOKEN = (os.environ.get("KV_REST_API_TOKEN")
            or os.environ.get("UPSTASH_REDIS_REST_TOKEN") or "").strip()
SERVERLESS = bool(KV_URL and KV_TOKEN)
KV_STATE = "sessionspy:state"
KV_LOCK = "sessionspy:lock"
KV_TEXTS = "sessionspy:texts"
KV_HALLS = "sessionspy:halls"
TEXTS_PATH = os.path.join(STATE_DIR, "texts.json")
LOCK_MS = 150000          # дольше самого долгого вызова функции
# Бронь продлевается заранее: на Vercel проверка идёт раз в минуту, а не раз
# в 20 секунд, и с запасом в 15 секунд бронь успевала бы протухнуть.
HOLD_RENEW_SECONDS = int(os.environ.get("HOLD_RENEW_SECONDS", "15"))

API = "https://api.telegram.org/bot%s/" % TOKEN

WEEKDAYS = ["понедельник", "вторник", "среда", "четверг", "пятница",
            "суббота", "воскресенье"]
WD_SHORT = ["пн", "вт", "ср", "чт", "пт", "сб", "вс"]
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля",
          "августа", "сентября", "октября", "ноября", "декабря"]
DOTS = ["🔴", "🟠", "🟡", "🟢", "🔵", "🟣", "🟤", "⚫", "⚪"]


def _movie_videos():
    """MOVIE_VIDEOS=948:imax.mp4 -> {948: 'imax.mp4'} (id фильма cinematica)"""
    out = {}
    for part in (os.environ.get("MOVIE_VIDEOS", "") or "").split(","):
        part = part.strip()
        if ":" in part:
            mid, fn = part.split(":", 1)
            try:
                out[int(mid)] = fn.strip()
            except ValueError:
                pass
    return out


MOVIE_VIDEOS = _movie_videos()



def _seat_anchors():
    """'imax:7,8,6@13.5; *:4,5@5' -> [('imax', [7,8,6], 13.5), ...]"""
    out = []
    for part in (os.environ.get("SEAT_ANCHORS", "") or "").split(";"):
        part = part.strip()
        if ":" not in part or "@" not in part:
            continue
        name, rest = part.split(":", 1)
        rows, center = rest.rsplit("@", 1)
        try:
            out.append((name.strip().lower(),
                        [int(r) for r in rows.split(",") if r.strip()],
                        float(center)))
        except ValueError:
            continue
    return out


SEAT_ANCHORS = _seat_anchors()


def anchor_for(hall_name, src="cm"):
    """Любимые ряды зала. Запасное правило «*» — только для CINEMATICA:
    у gtickets свои залы, там середина считается по геометрии."""
    hall = (hall_name or "").lower()
    fallback = None
    for name, rows, center in SEAT_ANCHORS:
        if name == "*":
            fallback = (rows, center)
        elif name in hall:
            return rows, center
    if src == "cm" and fallback:
        return fallback
    return None, None





if sys.stdout is None or sys.stderr is None:
    # запуск через pythonw: консоли нет, print() падал бы и рвал поток
    _logfile = open(os.path.join(STATE_DIR, "bot.log"), "a", encoding="utf-8",
                    buffering=1)
    sys.stdout = sys.stderr = _logfile


def log(*a):
    print(datetime.now().strftime("[%H:%M:%S]"), *a, flush=True)


# ----------------------------------------------------------------- состояние

_lock = threading.RLock()
STATE = {"chats": {}, "subs": {}, "next_id": 1, "offset": 0, "videos": {}}
POOL = ThreadPoolExecutor(max_workers=6)
# отдельный постоянный пул под опрос свободных мест: потоки живут долго,
# соединения к сайтам остаются открытыми и не платят за рукопожатие TLS
SEATS_POOL = ThreadPoolExecutor(max_workers=10, thread_name_prefix="seats")


_DIRTY = [False]


class Busy(Exception):
    """Замок состояния занят другим вызовом дольше, чем можно ждать."""


def kv(*cmd):
    r = requests.post(KV_URL, json=[str(c) for c in cmd],
                      headers={"Authorization": "Bearer " + KV_TOKEN}, timeout=10)
    out = r.json()
    if "error" in out:
        raise RuntimeError("redis %s: %s" % (cmd[0], out["error"]))
    return out.get("result")


def load_state():
    if SERVERLESS:
        raw, custom = kv("MGET", KV_STATE, KV_TEXTS)
        texts.set_overrides(json.loads(custom) if custom else {})
        # тёплый экземпляр функции помнит прошлый вызов — начинаем с чистого
        STATE.clear()
        STATE.update({"chats": {}, "subs": {}, "next_id": 1, "offset": 0, "videos": {}})
        if raw:
            STATE.update(json.loads(raw))
        _DIRTY[0] = False
        return
    try:
        texts.load_file(TEXTS_PATH)
    except Exception as e:
        log("не смог прочитать texts.json:", e)
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                STATE.update(json.load(f))
        except Exception as e:
            log("не смог прочитать state.json:", e)


def load_texts():
    """Только тексты — для бота на сервере, где состояние уже в памяти."""
    if SERVERLESS:
        custom = kv("GET", KV_TEXTS)
        texts.set_overrides(json.loads(custom) if custom else {})
    else:
        texts.load_file(TEXTS_PATH)


def save_texts():
    body = texts.to_json()
    if SERVERLESS:
        kv("SET", KV_TEXTS, body)
    else:
        tmp = TEXTS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, TEXTS_PATH)


def save_state():
    if SERVERLESS:
        _DIRTY[0] = True          # запишется одним разом в конце вызова
        return
    with _lock:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(STATE, f, ensure_ascii=False, indent=1)
        os.replace(tmp, STATE_PATH)


def flush_state():
    with _lock:
        body = json.dumps(STATE, ensure_ascii=False)
    kv("SET", KV_STATE, body)
    _DIRTY[0] = False


_UNLOCK = ("if redis.call('get', KEYS[1]) == ARGV[1] then "
           "return redis.call('del', KEYS[1]) else return 0 end")


class locked_state(object):
    """Вызов функции целиком под замком: прочитать → поработать → записать.

    Иначе webhook и ежеминутная проверка затирали бы изменения друг друга."""

    def __init__(self, wait):
        self.wait = wait
        self.token = None

    def __enter__(self):
        token = "%x" % random.getrandbits(64)
        deadline = time.time() + self.wait
        while kv("SET", KV_LOCK, token, "NX", "PX", LOCK_MS) != "OK":
            if time.time() >= deadline:
                raise Busy()
            time.sleep(0.4)
        self.token = token
        try:
            load_state()
            cm_login()
        except Exception:
            self._unlock()
            raise
        return self

    def __exit__(self, *exc):
        try:
            if _DIRTY[0]:
                flush_state()
        finally:
            self._unlock()
        return False

    def _unlock(self):
        try:
            kv("EVAL", _UNLOCK, 1, KV_LOCK, self.token)
        except Exception as e:
            log("не снял замок (сам истечёт):", e)


def bg(fn, *args):
    """Долгая работа: на сервере — в пуле, на Vercel — прямо в этом вызове,
    потому что после ответа функция замирает и пул бы не доработал."""
    if SERVERLESS:
        fn(*args)
    else:
        POOL.submit(fn, *args)


# ------------------------------------------------------------------ telegram

_tg_local = threading.local()


def _tg_session():
    s = getattr(_tg_local, "s", None)
    if s is None:
        s = requests.Session()
        s.mount("https://", requests.adapters.HTTPAdapter(
            pool_connections=4, pool_maxsize=8))
        _tg_local.s = s
    return s


def tg(method, **params):
    """Запрос к Telegram с повтором: соединение до api.telegram.org
    нередко не встаёт с первого раза, и без повтора кнопка молчит."""
    body = json.dumps(params, ensure_ascii=False).encode("utf-8")
    read = 70 if method == "getUpdates" else 25
    tries = 1 if method == "getUpdates" else 3
    for i in range(tries):
        try:
            r = _tg_session().post(
                API + method, data=body,
                headers={"Content-Type": "application/json"}, timeout=(6, read))
            out = json.loads(r.content.decode("utf-8"))
            # «message is not modified» — обычный двойной клик, не ошибка
            if not out.get("ok") and "not modified" not in str(out.get("description")):
                log("telegram %s -> %s" % (method, str(out)[:200]))
            return out
        except Exception as e:
            _tg_local.s = None
            if i == tries - 1:
                log("telegram %s -> %s" % (method, e))
                return {"ok": False}
            time.sleep(0.3)


def send(chat_id, text, keyboard=None, preview=False):
    p = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
         "link_preview_options": {"is_disabled": not preview}}
    if keyboard:
        p["reply_markup"] = {"inline_keyboard": keyboard}
    r = tg("sendMessage", **p)
    return (r.get("result") or {}).get("message_id") if r.get("ok") else None


def clip(text, limit):
    """Обрезка по целой строке: половина тега ломает разметку Telegram."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    nl = cut.rfind("\n")
    return (cut[:nl] if nl > limit // 2 else cut.rsplit("<", 1)[0]).rstrip() + "\n…"


def send_photo(chat_id, photo, caption, keyboard=None):
    p = {"chat_id": chat_id, "photo": photo, "caption": clip(caption, 1024),
         "parse_mode": "HTML"}
    if keyboard:
        p["reply_markup"] = {"inline_keyboard": keyboard}
    r = tg("sendPhoto", **p)
    return (r.get("result") or {}).get("message_id") if r.get("ok") else None


def send_video(chat_id, filename, caption):
    """Ролик из папки media: первый раз файлом, дальше по file_id."""
    cached = (STATE.get("videos") or {}).get(filename)
    if cached:
        r = tg("sendVideo", chat_id=chat_id, video=cached, caption=caption,
               parse_mode="HTML", supports_streaming=True)
        if r.get("ok"):
            return True

    path = os.path.join(MEDIA, filename)
    if not os.path.exists(path):
        log("нет файла", path)
        return False
    with open(path, "rb") as f:
        blob = f.read()

    boundary = "----cinematica%d" % random.getrandbits(48)
    parts = []
    for key, val in (("chat_id", str(chat_id)), ("caption", caption),
                     ("parse_mode", "HTML"), ("supports_streaming", "true")):
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                      % (boundary, key, val)).encode("utf-8"))
    parts.append(('--%s\r\nContent-Disposition: form-data; name="video"; '
                  'filename="%s"\r\nContent-Type: video/mp4\r\n\r\n'
                  % (boundary, filename)).encode("utf-8"))
    parts.append(blob)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))

    try:
        r = _tg_session().post(
            API + "sendVideo", data=b"".join(parts),
            headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary},
            timeout=(6, 180))
        res = json.loads(r.content.decode("utf-8"))
    except Exception as e:
        log("sendVideo:", e)
        return False
    if not res.get("ok"):
        return False
    vid = ((res.get("result") or {}).get("video") or {}).get("file_id")
    if vid:
        with _lock:
            STATE.setdefault("videos", {})[filename] = vid
        save_state()
    return True


def edit(chat_id, message_id, text, keyboard=None):
    p = {"chat_id": chat_id, "message_id": message_id, "text": text,
         "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
    if keyboard is not None:
        p["reply_markup"] = {"inline_keyboard": keyboard}
    return tg("editMessageText", **p)


def answer(callback_id, text=None):
    p = {"callback_query_id": callback_id}
    if text:
        p["text"] = text
    tg("answerCallbackQuery", **p)


def esc(s):
    return html.escape(str(s if s is not None else ""))


def register_commands():
    cmds = [
        {"command": "start", "description": "начало"},
        {"command": "new", "description": "новая напоминалка"},
        {"command": "list", "description": "мои напоминалки"},
        {"command": "test", "description": "показать пример уведомления"},
        {"command": "phone", "description": "телефон-будильник"},
        {"command": "alarm", "description": "проверить будильник на телефоне"},
        {"command": "help", "description": "как это работает"},
    ]
    for scope in ({"type": "default"}, {"type": "all_private_chats"},
                  {"type": "all_group_chats"}, {"type": "all_chat_administrators"}):
        tg("setMyCommands", commands=cmds, scope=scope)


# ------------------------------------------------------------- участники чата

def remember_chat(chat):
    cid = str(chat["id"])
    with _lock:
        c = STATE["chats"].setdefault(cid, {"members": {}})
        c["title"] = chat.get("title") or chat.get("username") or "личный чат"
        c["type"] = chat.get("type")
    return c


def remember_user(chat_id, user):
    if not user or user.get("is_bot"):
        return
    with _lock:
        c = STATE["chats"].setdefault(str(chat_id), {"members": {}})
        c.setdefault("members", {})[str(user["id"])] = {
            "name": (user.get("first_name") or "друг").strip(),
            "username": user.get("username"),
        }


def pull_admins(chat_id):
    r = tg("getChatAdministrators", chat_id=chat_id)
    for m in (r.get("result") or []):
        remember_user(chat_id, m.get("user"))


def mentions(chat_id):
    c = STATE["chats"].get(str(chat_id)) or {}
    if c.get("type") == "private":
        return ""
    out = []
    for uid, u in (c.get("members") or {}).items():
        if u.get("username"):
            out.append("@" + u["username"])
        else:
            out.append('<a href="tg://user?id=%s">%s</a>'
                       % (uid, esc(u.get("name") or "друг")))
    return " ".join(out)


def is_owner(user_id):
    return bool(OWNER_ID) and int(user_id or 0) == OWNER_ID


# ------------------------------------------------------------------- кэш

_cache = {}
_cache_lock = threading.RLock()


def cached(key, ttl, fn):
    now = time.time()
    with _cache_lock:
        hit = _cache.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    with _cache_lock:
        _cache[key] = (now, val)
    return val


def is_warm(key, ttl):
    """Лежит ли ответ в кэше — чтобы не мигать заглушкой на быстром шаге."""
    with _cache_lock:
        hit = _cache.get(key)
    return bool(hit) and time.time() - hit[0] < ttl


def movies(kind):
    return cached("movies:%s" % kind, 300, lambda: cat.movies(kind))


def sessions(movie, src=None, ttl=60):
    key = "ss:%s:%s" % (movie["key"], src or "all")
    return cached(key, ttl, lambda: cat.sessions(movie, src))


def drop_sessions(movie, src=None):
    with _cache_lock:
        _cache.pop("ss:%s:%s" % (movie["key"], src or "all"), None)


def free_seats(s):
    return cached("free:%s" % s["sid"], 45, lambda: cat.free_seats(s))


def free_map(ss, limit=45):
    ss = ss[:limit]
    if not ss:
        return {}
    try:
        got = list(SEATS_POOL.map(free_seats, ss))
    except Exception:
        got = [free_seats(s) for s in ss]
    return {s["sid"]: n for s, n in zip(ss, got)}


# -------------------------------------------------------------- формат

def d_key(iso):
    try:
        return datetime.strptime(iso, "%Y-%m-%d")
    except Exception:
        return datetime.max


def d_long(iso):
    """'2026-08-13' -> 'четверг, 13 августа'"""
    try:
        dt = datetime.strptime(iso, "%Y-%m-%d")
        return "%s, %d %s" % (WEEKDAYS[dt.weekday()], dt.day, MONTHS[dt.month - 1])
    except Exception:
        return iso


def d_short(iso):
    try:
        dt = datetime.strptime(iso, "%Y-%m-%d")
        return "%02d.%02d %s" % (dt.day, dt.month, WD_SHORT[dt.weekday()])
    except Exception:
        return iso


def card(title, venue, ss, with_free=True):
    """Сеансы: каждая дата — своя цитата, каждый сеанс со своей меткой."""
    ss = sorted(ss, key=lambda x: (d_key(x["date"]), x["time"]))
    free = free_map(ss) if with_free else {}

    out = ["🎬 <b>%s</b>" % esc(title)]
    if venue:
        out.append("📍 %s" % esc(venue))

    by_date = {}
    for s in ss:
        by_date.setdefault(s["date"], []).append(s)

    i = 0
    blocks = []
    for date in sorted(by_date, key=d_key):
        rows = []
        for s in by_date[date]:
            dot = DOTS[i % len(DOTS)]
            i += 1
            bits = [s["time"]]
            if s.get("hall"):
                bits.append(esc(s["hall"]))
            if s.get("price"):
                bits.append(esc(s["price"]))
            n = free.get(s["sid"])
            if n is not None:
                bits.append("свободно %d" % n)
            rows.append("%s <b>%s</b> · %s" % (dot, bits[0], " · ".join(bits[1:])))
        blocks.append("\n<b>%s</b>\n<blockquote>%s</blockquote>"
                      % (esc(d_long(date)), "\n".join(rows)))

    # режем по целым дням: обрывок посреди тега Telegram не примет
    size = len("\n".join(out))
    for n, b in enumerate(blocks):
        if size + len(b) + 1 > 3800 and n:
            out.append("\n…и ещё %d %s — покажу в напоминании."
                       % (len(blocks) - n, _days_word(len(blocks) - n)))
            break
        out.append(b)
        size += len(b) + 1
    return "\n".join(out)


def _seats_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return "место"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "места"
    return "мест"


def _days_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return "день"
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return "дня"
    return "дней"


# --------------------------------------------------------------- подписки

def mid_hash(key):
    return hashlib.md5(key.encode("utf-8")).hexdigest()[:8]


def find_movie(kind, h):
    for k in (kind, "s" if kind == "t" else "t"):
        for m in movies(k):
            if mid_hash(m["key"]) == h:
                return m
    return None


def new_sub(chat_id, movie, kind, venue, date=None, hall_id=None, hall=None,
            time_=None, seats=None, owner=None, want_time=None):
    with _lock:
        sid = str(STATE["next_id"])
        STATE["next_id"] += 1
        STATE["subs"][sid] = {
            "id": sid,
            "chat_id": chat_id,
            "owner": owner,
            "kind": kind,
            "key": movie["key"],
            "title": movie["title"],
            "poster": movie.get("poster"),
            "srcs": movie["src"],
            "src": venue["src"],
            "cinema_id": venue["cinema_id"],
            "cinema": venue["title"],
            "date": date,
            "hall_id": hall_id,
            "hall": hall,
            "time": time_,
            # ориентир: сеансов ещё нет, возьмём ближайший к этому часу
            "want_time": want_time,
            "seats": seats,
            "seen": [],
            "reminders": 0,
            "last_remind": 0,
            "hold": None,
            "created": time.time(),
        }
    save_state()
    return STATE["subs"][sid]


def sub_movie(sub):
    return {"key": sub["key"], "title": sub["title"],
            "poster": sub.get("poster"), "src": sub["srcs"]}


def sub_matches(sub, s):
    if sub.get("cinema_id") and s["cinema_id"] != sub["cinema_id"]:
        return False
    if sub.get("date") and s["date"] != sub["date"]:
        return False
    if sub.get("hall_id") and str(s["hall_id"]) != str(sub["hall_id"]):
        return False
    if sub.get("time") and s["time"] != sub["time"]:
        return False
    return True


def sub_title(sub):
    bits = [sub["title"], sub["cinema"]]
    bits.append(d_short(sub["date"]) if sub.get("date") else "любая новая дата")
    bits.append(sub.get("hall") or "все залы")
    if sub.get("time"):
        bits.append(sub["time"])
    elif sub.get("want_time"):
        bits.append("ближе к %s" % sub["want_time"])
    else:
        bits.append("все сеансы")
    if sub.get("seats"):
        bits.append("автобронь на %d" % sub["seats"])
    return " · ".join(bits)


def booking_ready(sub):
    """Автобронь доступна только владельцу — чужая бронь ломает сеанс другим.

    Нужны дата и зал. Время не обязательно: у фильма из «скоро» сеансов
    ещё нет, там бот берёт ближайший к ориентиру.
    """
    return bool(sub.get("seats") and sub.get("date") and sub.get("hall_id")
                and is_owner(sub.get("owner")))


# ------------------------------------------------------------------- мастер
#
# Весь выбор зашит в саму кнопку, в памяти процесса ничего не хранится —
# поэтому кнопки работают и после перезапуска бота.
#
#   cat|t                                  раздел
#   v|t|<хэш>                              площадки фильма
#   s|t|<хэш>|<площадка>                   сеансы
#   cfg|t|<хэш>|<площадка>                 начать настройку уведомления
#   d|t|<хэш>|<площадка>|<дата|any>
#   h|...|<зал|all>
#   tm|...|<время|all>
#   n|...|<мест>

SEP = "|"


def render(chat_id, message_id, is_photo, text, kb, photo=None):
    """Перерисовывает экран мастера в том же сообщении.

    Текст правится на месте. Когда экран меняет вид — с текста на постер
    или обратно, — Telegram править не даёт, поэтому сообщение заменяется.
    """
    want_photo = bool(photo)
    if want_photo == is_photo:
        if want_photo:
            tg("editMessageCaption", chat_id=chat_id, message_id=message_id,
               caption=clip(text, 1024), parse_mode="HTML",
               reply_markup={"inline_keyboard": kb})
        else:
            edit(chat_id, message_id, text, kb)
        return
    tg("deleteMessage", chat_id=chat_id, message_id=message_id)
    if want_photo and send_photo(chat_id, photo, text, kb):
        return
    send(chat_id, text, kb)


def busy(chat_id, message_id, is_photo, text):
    """Заглушка на время долгого запроса — экран не должен молчать."""
    if is_photo:
        tg("editMessageCaption", chat_id=chat_id, message_id=message_id,
           caption=text, parse_mode="HTML")
    else:
        edit(chat_id, message_id, text, [])


def kb_categories():
    return [[{"text": T("btn_today"), "callback_data": "cat|t"}],
            [{"text": T("btn_soon"), "callback_data": "cat|s"}]]


def show_start(chat_id, message_id=None, is_photo=False, with_menu=False):
    text = T("start")
    if message_id:
        render(chat_id, message_id, is_photo, text, kb_categories())
    else:
        send(chat_id, text, kb_categories())


def show_hello(chat_id):
    """Приветствие. Бот работает только командами, поэтому заодно убирает
    нижнее меню, которое могло остаться у пользователя от прежней версии."""
    tg("sendMessage", chat_id=chat_id, parse_mode="HTML",
       reply_markup={"remove_keyboard": True}, text=T("hello"))


def short(s, n=40):
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def video_button(sub_or_movie):
    """Кнопка «Почему IMAX» — если к фильму привязан ролик."""
    srcs = sub_or_movie.get("srcs") or sub_or_movie.get("src") or {}
    cm_id = srcs.get("cm") if isinstance(srcs, dict) else None
    if cm_id and int(cm_id) in MOVIE_VIDEOS:
        return [{"text": T("btn_video"), "callback_data": "vid|%s" % cm_id}]
    return None


def pager(page, pages, cb):
    """Строка листалки: ‹ 2/5 ›. cb(page) собирает callback_data."""
    if pages <= 1:
        return None
    row = []
    if page > 0:
        row.append({"text": "‹", "callback_data": cb(page - 1)})
    row.append({"text": "%d/%d" % (page + 1, pages), "callback_data": "noop"})
    if page < pages - 1:
        row.append({"text": "›", "callback_data": cb(page + 1)})
    return row


MOVIES_PER_PAGE = 8
DATES_PER_PAGE = 12


def show_movies(chat_id, message_id, is_photo, kind, page=0):
    lst = movies(kind)
    if not lst:
        render(chat_id, message_id, is_photo,
             T("movies_empty") if kind == "s" else T("movies_fail"),
             kb_categories())
        return
    pages = max(1, (len(lst) + MOVIES_PER_PAGE - 1) // MOVIES_PER_PAGE)
    page = max(0, min(page, pages - 1))
    chunk = lst[page * MOVIES_PER_PAGE:(page + 1) * MOVIES_PER_PAGE]

    kb = [[{"text": short(m["title"]),
            "callback_data": SEP.join(["v", kind, mid_hash(m["key"])])}]
          for m in chunk]
    nav = pager(page, pages, lambda p: SEP.join(["cat", kind, str(p)]))
    if nav:
        kb.append(nav)
    kb.append([{"text": T("btn_back"), "callback_data": "home"}])
    head = T("section_today") if kind == "t" else T("section_soon")
    render(chat_id, message_id, is_photo,
           T("movies", section=esc(head), count=len(lst)), kb)


def movie_info(m, limit=1000):
    """Подпись к постеру: название, факты, режиссёр, актёры, описание."""
    i = m.get("info") or {}
    head = "🎬 <b>%s</b>" % esc(m["title"])
    facts = []
    for key, label in (("year", ""), ("genre", ""), ("age", ""),
                       ("duration", ""), ("format", "")):
        v = i.get(key)
        if v:
            facts.append(esc(str(v).strip(" ,")))
    line2 = " · ".join(facts)
    body = []
    if i.get("director"):
        body.append("Режиссёр: %s" % esc(i["director"]))
    if i.get("cast"):
        body.append("В ролях: %s" % esc(short(i["cast"], 120)))
    if i.get("rating"):
        body.append("Рейтинг: %s" % esc(i["rating"]))
    desc = re.sub(r"\s+", " ", i.get("desc") or "").strip()
    if desc:
        body.append("\n" + esc(short(desc, 300)))

    text = head + (("\n<i>%s</i>" % line2) if line2 else "")
    if body:
        text += "\n\n<blockquote>%s</blockquote>" % "\n".join(body)
    return text[:limit]


def show_venues(chat_id, message_id, is_photo, kind, m, ss):
    """Постер с описанием и список кинотеатров — одним сообщением."""
    vs = cat.venues(ss)
    if not vs:
        # расписание ещё не открыто — показываем все площадки города,
        # чтобы можно было ждать конкретный кинотеатр и бронировать в нём
        kb = [[{"text": T("btn_any_cinema"),
                "callback_data": SEP.join(["n", kind, mid_hash(m["key"]),
                                           "any", "any", "all", "all", "0"])}]]
        for v in all_venues():
            kb.append([{"text": ("⭐ " if v["src"] == "cm" else "") + short(v["title"], 30),
                        "callback_data": SEP.join(["s", kind, mid_hash(m["key"]),
                                                   v["cinema_id"]])}])
        kb.append([{"text": T("btn_back"), "callback_data": "cat" + SEP + kind}])
        render(chat_id, message_id, is_photo,
               movie_info(m, 700) + "\n\n" + T("schedule_closed"), kb, m.get("poster"))
        return
    kb = []
    for v in vs:
        n = sum(1 for s in ss if s["cinema_id"] == v["cinema_id"])
        kb.append([{"text": "%s%s · %d сеансов"
                            % ("⭐ " if v["src"] == "cm" else "", short(v["title"], 28), n),
                    "callback_data": SEP.join(["s", kind, mid_hash(m["key"]),
                                               v["cinema_id"]])}])
    vb = video_button(m)
    if vb:
        kb.append(vb)
    kb.append([{"text": T("btn_back"), "callback_data": "cat" + SEP + kind}])
    render(chat_id, message_id, is_photo,
           movie_info(m, 700) + "\n\n" + T("choose_cinema"), kb, m.get("poster"))


def show_sessions(chat_id, message_id, is_photo, kind, m, ss, cinema_id,
                  user_id=None):
    mine = [s for s in ss if s["cinema_id"] == cinema_id]
    venue = mine[0]["cinema"] if mine else venue_title(cinema_id)
    h = mid_hash(m["key"])
    kb = []
    vb = video_button(m)
    if vb:
        kb.append(vb)
    kb.append([{"text": T("btn_notify"),
                "callback_data": SEP.join(["cfg", kind, h, cinema_id])}])
    if is_owner(user_id):
        # владельцу — та же настройка, но сразу видно, что там есть автобронь
        kb.append([{"text": T("btn_autobook"),
                    "callback_data": SEP.join(["cfg", kind, h, cinema_id])}])
    kb.append([{"text": T("btn_back"), "callback_data": SEP.join(["v", kind, h])}])
    if not mine:
        render(chat_id, message_id, is_photo,
               T("cinema_empty", title=esc(m["title"]), cinema=esc(venue)), kb)
        return
    render(chat_id, message_id, is_photo, card(m["title"], venue, mine), kb)


def choose_dates(ss, cinema_id):
    """Даты для настройки: дни, что уже есть на сайте (на них можно сразу
    включить автобронь), и дни впереди, которых в расписании ещё нет.
    Возвращает [(дата, есть ли сеансы)] по порядку."""
    today = datetime.now().date()
    on_site = {s["date"] for s in ss if s["cinema_id"] == cinema_id
               and s["date"] >= today.strftime("%Y-%m-%d")}
    days = set(on_site)
    for i in range(1, DAYS_AHEAD + 1):
        days.add((today + timedelta(days=i)).strftime("%Y-%m-%d"))
    return [(iso, iso in on_site) for iso in sorted(days)]


def show_dates(chat_id, message_id, is_photo, kind, m, ss, cinema_id, page=0,
               user_id=None):
    h = mid_hash(m["key"])
    base = SEP.join(["d", kind, h, cinema_id])
    days = choose_dates(ss, cinema_id)
    pages = max(1, (len(days) + DATES_PER_PAGE - 1) // DATES_PER_PAGE)
    page = max(0, min(page, pages - 1))

    kb = [[{"text": T("btn_any_change"),
            "callback_data": base + SEP + "any"}]]
    row = []
    for iso, on_site in days[page * DATES_PER_PAGE:(page + 1) * DATES_PER_PAGE]:
        row.append({"text": ("🎬 " if on_site else "") + d_short(iso),
                    "callback_data": base + SEP + iso})
        if len(row) == 3:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    nav = pager(page, pages, lambda p: SEP.join(["cfg", kind, h, cinema_id, str(p)]))
    if nav:
        kb.append(nav)
    kb.append([{"text": T("btn_back"), "callback_data": SEP.join(["s", kind, h, cinema_id])}])
    render(chat_id, message_id, is_photo,
         T("dates", title=esc(m["title"]),
           hint=book_hint(user_id, "конкретную дату")), kb)


def halls_of(ss, cinema_id):
    out = {}
    for s in ss:
        if s["cinema_id"] == cinema_id and s.get("hall"):
            out[str(s["hall_id"])] = s["hall"]
    return out


_HALLS = {"map": {}, "ts": 0}
HALLS_TTL = 6 * 3600


def build_hall_index(limit=None):
    """Залы кинотеатров по текущему расписанию всех фильмов.

    У фильма из «скоро» сеансов ещё нет, и залы для автоброни берутся
    отсюда. Первых нескольких фильмов мало: большие залы (IMAX, ATMOS)
    часто заняты одним-двумя фильмами, поэтому смотрим всю афишу."""
    found = dict(_HALLS["map"])

    def fetch(m):
        try:
            return sessions(m, ttl=900)
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=8) as ex:
        for ss in ex.map(fetch, movies("t")[:limit]):
            for s in ss:
                if s.get("hall"):
                    found.setdefault(s["cinema_id"], {})[str(s["hall_id"])] = s["hall"]
    with _lock:
        _HALLS["map"], _HALLS["ts"] = found, time.time()
    if SERVERLESS:
        try:
            kv("SET", KV_HALLS, json.dumps(_HALLS, ensure_ascii=False))
        except Exception as e:
            log("индекс залов не сохранён:", e)
    return found


def load_hall_index():
    """На Vercel память живёт недолго — индекс залов хранится в Redis."""
    if SERVERLESS and not _HALLS["map"]:
        try:
            raw = kv("GET", KV_HALLS)
            if raw:
                d = json.loads(raw)
                with _lock:
                    _HALLS["map"], _HALLS["ts"] = d.get("map") or {}, d.get("ts") or 0
        except Exception as e:
            log("индекс залов не прочитан:", e)


def halls_stale():
    load_hall_index()
    return not _HALLS["map"] or time.time() - _HALLS["ts"] > HALLS_TTL


def cinema_halls(cinema_id):
    """Залы кинотеатра, когда у самого фильма сеансов ещё нет."""
    if halls_stale() or cinema_id not in _HALLS["map"]:
        build_hall_index()
    return _HALLS["map"].get(cinema_id, {})


def all_venues():
    return cached("venues", 3600, cat.all_venues)


def venue_title(cinema_id):
    for v in all_venues():
        if v["cinema_id"] == cinema_id:
            return v["title"]
    return cinema_id


def halls_for(ss, cinema_id):
    """Все залы кинотеатра: и те, где фильм уже идёт, и остальные —
    фильм могут поставить в IMAX позже."""
    out = dict(cinema_halls(cinema_id)) if cinema_id not in ("any", None) else {}
    out.update(halls_of(ss, cinema_id))
    return out


def on_date(ss, cinema_id, date):
    """Сеансы фильма в кинотеатре на выбранный день."""
    return [s for s in ss if s["cinema_id"] == cinema_id
            and (date == "any" or s["date"] == date)]


PREF_TIMES = ["10:00", "13:00", "16:00", "19:00", "21:00", "23:00"]


def minutes(hhmm):
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return 0


def split_time(tm):
    """Кнопка времени: точное время, ориентир «~19:00» или «любое»."""
    if not tm or tm == "all":
        return None, None
    if tm.startswith("~"):
        return None, tm[1:]
    return tm, None


def book_hint(user_id, need):
    """Владельцу подсказываем, чего не хватает для автоброни."""
    if not is_owner(user_id):
        return ""
    return T("book_hint", need=need)


def hid_rank(count, hid):
    return 0 if hid in count else 1


def _sessions_word(n):
    if n % 10 == 1 and n % 100 != 11:
        return "сеанс"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "сеанса"
    return "сеансов"


def show_halls(chat_id, message_id, is_photo, kind, m, ss, cinema_id, date,
               user_id=None):
    h = mid_hash(m["key"])
    base = SEP.join(["h", kind, h, cinema_id, date])
    kb = [[{"text": T("btn_any_hall"), "callback_data": base + SEP + "all"}]]
    count = {}
    if date != "any":
        for s in on_date(ss, cinema_id, date):
            count[str(s["hall_id"])] = count.get(str(s["hall_id"]), 0) + 1
    # залы с сеансами на этот день — первыми и с числом сеансов
    for hid, name in sorted(halls_for(ss, cinema_id).items(),
                            key=lambda kv: (hid_rank(count, kv[0]), kv[1])):
        label = short(name, 30) + (" · %d %s" % (count[hid], _sessions_word(count[hid]))
                                   if hid in count else "")
        kb.append([{"text": label, "callback_data": base + SEP + hid}])
    vb = video_button(m)
    if vb:
        kb.append(vb)
    kb.append([{"text": T("btn_back"), "callback_data": SEP.join(["cfg", kind, h, cinema_id])}])
    render(chat_id, message_id, is_photo,
         T("halls", title=esc(m["title"]),
           date=esc("любая дата" if date == "any" else d_long(date)),
           hint=book_hint(user_id, "конкретный зал")), kb)


def show_times(chat_id, message_id, is_photo, kind, m, ss, cinema_id, date,
               hall, user_id=None):
    h = mid_hash(m["key"])
    base = SEP.join(["tm", kind, h, cinema_id, date, hall])
    times = sorted({s["time"] for s in on_date(ss, cinema_id, date)
                    if hall == "all" or str(s["hall_id"]) == hall})
    # у фильма из «скоро» сеансов ещё нет — тогда спрашиваем ориентир
    guess = not times
    kb = [[{"text": "Любое время" if not guess else "Любое — первый сеанс",
            "callback_data": base + SEP + "all"}]]
    row = []
    for t in (PREF_TIMES if guess else times):
        row.append({"text": ("≈ " + t) if guess else t,
                    "callback_data": base + SEP + (("~" + t) if guess else t)})
        if len(row) == 4:
            kb.append(row)
            row = []
    if row:
        kb.append(row)
    kb.append([{"text": T("btn_back"),
                "callback_data": SEP.join(["d", kind, h, cinema_id, date])}])
    note = T("times_note_guess") if guess else T("times_note")
    render(chat_id, message_id, is_photo,
           T("times", title=esc(m["title"]),
             date=esc("любая дата" if date == "any" else d_long(date)),
             hall=esc(halls_for(ss, cinema_id).get(hall, "любой зал")), note=note,
             hint=book_hint(user_id, "зал и дату — время можно любое")
             if hall == "all" or date == "any" else ""), kb)


def show_seats(chat_id, message_id, is_photo, kind, m, ss, cinema_id, date, hall, tm):
    h = mid_hash(m["key"])
    base = SEP.join(["n", kind, h, cinema_id, date, hall, tm])
    # сайт берёт больше 6 мест одним заказом (проверено на 7) — даём до 10
    kb = [[{"text": "%d" % n, "callback_data": base + SEP + str(n)} for n in range(1, 6)],
          [{"text": "%d" % n, "callback_data": base + SEP + str(n)} for n in range(6, 11)],
          [{"text": "Без автоброни", "callback_data": base + SEP + "0"}],
          [{"text": T("btn_back"),
            "callback_data": SEP.join(["h", kind, h, cinema_id, date, hall])}]]
    warn = ("" if BOOK_PHONE else
            "\n\n⚠️ Сейчас автобронь не заработает: в <code>.env</code> пустой "
            "<code>BOOK_PHONE</code>.")
    exact, want = split_time(tm)
    if exact:
        when = exact
        rule = "Возьму сеанс в %s." % exact
    elif want:
        when = "≈ " + want
        rule = "Точных сеансов ещё нет — возьму тот, что окажется ближе к %s." % want
    else:
        when = "любое время"
        rule = "Возьму первый сеанс этого дня в выбранном зале."
    render(chat_id, message_id, is_photo,
           T("seats", title=esc(m["title"]), date=esc(d_long(date)),
             hall=esc(halls_for(ss, cinema_id).get(hall, "зал")),
             when=esc(when), rule=rule, warn=warn), kb)


def finish(chat_id, message_id, is_photo, user_id, kind, m, ss, cinema_id,
           date="any", hall="all", tm="all", seats=0):
    vs = cat.venues(ss)
    if cinema_id == "any":     # ждём сеансы в любом кинотеатре обоих сетей
        venue = {"src": None, "cinema_id": None, "title": "любой кинотеатр"}
    else:
        venue = next((v for v in vs if v["cinema_id"] == cinema_id), None)
    if not venue:
        venue = {"src": "cm" if cinema_id == "cm" else "gt",
                 "cinema_id": cinema_id, "title": venue_title(cinema_id)}

    exact, want = split_time(tm)
    sub = new_sub(chat_id, m, kind, venue,
                  date=None if date == "any" else date,
                  hall_id=None if hall == "all" else hall,
                  hall=None if hall == "all" else halls_for(ss, cinema_id).get(hall),
                  time_=exact, want_time=want,
                  seats=seats if (seats and is_owner(user_id)) else None,
                  owner=user_id)

    matched = [s for s in ss if sub_matches(sub, s)]
    with _lock:
        sub["seen"] = [s["sid"] for s in matched]
    save_state()

    status = (T("sub_on_any") if not sub.get("date") else
              T("sub_on_has") if matched else T("sub_on_wait"))
    text = T("sub_on", sub=esc(sub_title(sub)), status=status)
    if sub.get("seats"):
        text += ("\n\n🎟 Автобронь на %d %s: %s"
                 % (sub["seats"], _seats_word(sub["seats"]),
                    "возьму сеанс ближе к %s" % sub["want_time"]
                    if sub.get("want_time") else
                    "возьму сеанс в %s" % sub["time"] if sub.get("time") else
                    "возьму первый сеанс этого дня"))
    kb = []
    vb = video_button(sub)
    if vb:
        kb.append(vb)
    kb.append([{"text": T("btn_off"), "callback_data": "off%s%s" % (SEP, sub["id"])}])
    render(chat_id, message_id, is_photo, text, kb)

    if sub.get("seats") and not BOOK_PHONE:
        send(chat_id, "⚠️ Автобронь не включится: в <code>.env</code> пустой "
                      "<code>BOOK_PHONE</code>.")
    elif booking_ready(sub) and matched:
        bg(do_booking, sub)


def on_callback(cb):
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    mid = msg.get("message_id")
    user = cb.get("from") or {}
    uid = user.get("id")
    remember_chat(chat)
    remember_user(chat_id, user)
    is_photo = bool(msg.get("photo"))
    answer(cb["id"])
    log("нажатие %s от %s" % (data, uid))

    p = data.split(SEP)
    step = p[0]
    try:
        if step == "home":
            show_start(chat_id, mid, is_photo)
            return
        if step == "noop":
            return
        if step == "cat":
            if not is_warm("movies:%s" % p[1], 300):
                busy(chat_id, mid, is_photo, T("busy_movies"))
            show_movies(chat_id, mid, is_photo, p[1], int(p[2]) if len(p) > 2 else 0)
            return
        if step == "vid":
            send_movie_video(chat_id, int(p[1]))
            return
        if step == "off":
            with _lock:
                sub = STATE["subs"].pop(p[1], None)
            save_state()
            if sub and sub.get("hold"):
                release_hold(sub)
                phone_event(sub, "clear")
            edit(chat_id, mid, T("sub_off") if sub else "Уже отключена.", [])
            return
        if step == "free":
            if not is_owner(uid):
                answer(cb["id"], "Бронью управляет только владелец бота")
                return
            sub = STATE["subs"].get(p[1])
            if not sub or not sub.get("hold"):
                answer(cb["id"], "Бронь уже снята")
                return
            sub_release(sub)
            return
        if step in ("paid", "again"):
            if not is_owner(uid):
                answer(cb["id"], "Бронью управляет только владелец бота")
                return
            sub = STATE["subs"].get(p[1])
            if not sub:
                answer(cb["id"], "Подписка уже отключена")
                return
            if step == "paid":
                sub_paid(sub)
            else:
                bg(do_booking, sub, True)
            return

        kind = p[1]
        m = find_movie(kind, p[2])
        if not m:
            edit(chat_id, mid, "Фильм пропал из афиши.", kb_categories())
            return
        if not is_warm("ss:%s:all" % m["key"], 60):
            busy(chat_id, mid, is_photo,
                 T("busy_sessions", title=esc(m["title"])))
        ss = sessions(m)

        if step == "v":
            show_venues(chat_id, mid, is_photo, kind, m, ss)
        elif step == "s":
            show_sessions(chat_id, mid, is_photo, kind, m, ss, p[3], uid)
        elif step == "cfg":
            show_dates(chat_id, mid, is_photo, kind, m, ss, p[3],
                       int(p[4]) if len(p) > 4 else 0, uid)
        elif step == "d":
            if halls_stale() or p[3] not in _HALLS["map"]:
                busy(chat_id, mid, is_photo, "🏛 Собираю список залов…")
            show_halls(chat_id, mid, is_photo, kind, m, ss, p[3], p[4], uid)
        elif step == "h":
            show_times(chat_id, mid, is_photo, kind, m, ss, p[3], p[4], p[5], uid)
        elif step == "tm":
            cinema_id, date, hall, tm = p[3], p[4], p[5], p[6]
            # время не обязательно: у фильма из «скоро» его ещё не существует
            can_book = is_owner(uid) and date != "any" and hall != "all"
            if can_book:
                show_seats(chat_id, mid, is_photo, kind, m, ss, cinema_id, date, hall, tm)
            else:
                finish(chat_id, mid, is_photo, uid, kind, m, ss, cinema_id, date, hall, tm)
        elif step == "n":
            if p[3] == "any":          # фильм совсем без сеансов
                finish(chat_id, mid, is_photo, uid, kind, m, ss, "any", "any", "all", "all", 0)
            else:
                if not is_owner(uid):
                    answer(cb["id"], "Автобронь доступна только владельцу")
                    return
                finish(chat_id, mid, is_photo, uid, kind, m, ss,
                       p[3], p[4], p[5], p[6], int(p[7]))
    except Exception as e:
        log("callback error:", data, e)
        traceback.print_exc()
        answer(cb["id"], "Что-то пошло не так, попробуйте ещё раз")


# ------------------------------------------------------------------ команды

# Живая проверка автоброни: реальный сеанс, реальная бронь, реальная ссылка.
TEST_BOOKING = {"movie": 956, "cinema": "cm", "time": "15:10", "seats": 6}


def cmd_book_test(chat_id, user_id):
    """Бронирует места на настоящем сеансе — так видно, что фича работает.

    Бронь настоящая: место занимается на сайте на 10 минут. Поэтому
    доступна только владельцу, как и обычная автобронь.
    """
    cfg = TEST_BOOKING
    send(chat_id, "🧪 <b>Проверка автоброни</b>\n\n<blockquote>Беру настоящий "
                  "сеанс: фильм %s, %s, %s, %d мест. Бронь живая — места "
                  "займутся на сайте.</blockquote>"
                  % (cfg["movie"], cat.CM_LABEL, cfg["time"], cfg["seats"]))
    m = next((x for x in movies("t") if x["src"].get("cm") == cfg["movie"]), None)
    if not m:
        send(chat_id, "Фильма %s нет в сегодняшней афише." % cfg["movie"])
        return
    ss = [s for s in sessions(m, "cm")
          if s["cinema_id"] == cfg["cinema"] and s["time"] == cfg["time"]]
    if not ss:
        send(chat_id, "Сеанса в %s сегодня нет." % cfg["time"])
        return
    s = sorted(ss, key=lambda x: x["date"])[0]
    venue = {"src": "cm", "cinema_id": "cm", "title": cat.CM_LABEL}
    sub = new_sub(chat_id, m, "t", venue, date=s["date"], hall_id=s["hall_id"],
                  hall=s["hall"], time_=s["time"], seats=cfg["seats"],
                  owner=user_id)
    with _lock:
        sub["seen"] = [x["sid"] for x in ss]
    save_state()
    send(chat_id, "Сеанс найден: <b>%s</b> · %s · %s\nБронирую %d мест "
                  "в середине зала…"
                  % (esc(s["hall"]), esc(d_long(s["date"])), s["time"], cfg["seats"]))
    do_booking(sub)
    send(chat_id, "Готово. Бронь ведёт себя как обычная: не оплатите — "
                  "через 10 минут забронирую заново. Чтобы прекратить, "
                  "нажмите «Отключить».",
         [[{"text": "🛑 Отключить проверку",
            "callback_data": "off%s%s" % (SEP, sub["id"])}]])


def cmd_list(chat_id):
    subs = [s for s in STATE["subs"].values() if s["chat_id"] == chat_id]
    if not subs:
        send(chat_id, T("list_empty"))
        return
    for s in subs:
        send(chat_id, T("list_item", sub=esc(sub_title(s))),
             [[{"text": T("btn_off"), "callback_data": "off%s%s" % (SEP, s["id"])}]])


def on_message(m):
    chat = m.get("chat") or {}
    chat_id = chat.get("id")
    remember_chat(chat)
    remember_user(chat_id, m.get("from"))
    for u in (m.get("new_chat_members") or []):
        remember_user(chat_id, u)
    if m.get("new_chat_members") and chat.get("type") != "private":
        pull_admins(chat_id)
        send(chat_id, T("group_hello"))
        save_state()
        return

    text = (m.get("text") or "").strip()
    cmd = text.split()[0].split("@")[0].lower() if text else ""
    uid = (m.get("from") or {}).get("id")
    # Команды слушаются только от владельца, остальных бот не замечает
    if not cmd.startswith("/") or not is_owner(uid):
        save_state()
        return

    if cmd in ("/start", "/menu"):
        if chat.get("type") != "private":
            pull_admins(chat_id)
        show_hello(chat_id)
    elif cmd == "/new":
        if chat.get("type") != "private":
            pull_admins(chat_id)
        show_start(chat_id)
    elif cmd == "/list":
        cmd_list(chat_id)
    elif cmd == "/help":
        send(chat_id, T("help"))
    elif cmd == "/test":
        # живая проверка автоброни
        bg(cmd_book_test, chat_id, uid)
    elif cmd == "/phone" and chat.get("type") == "private":
        cmd_phone(chat_id, uid)
    elif cmd == "/alarm" and chat.get("type") == "private":
        phone_test(uid)
        send(chat_id, T("alarm_sent"))
    elif cmd in ("/texts", "/edit") and chat.get("type") == "private":
        if PUBLIC_URL:
            send(chat_id, "✏️ <b>Тексты бота</b>\n\nОткройте редактор: в нём видно, "
                          "какой блок вы меняете и как он будет выглядеть.",
                 [[{"text": "✏️ Открыть редактор",
                    "web_app": {"url": PUBLIC_URL + "/editor/"}}]])
        else:
            send(chat_id, "Редактор работает только на сервере с PUBLIC_URL.")
    save_state()


def handle_update(u):
    try:
        if "message" in u:
            on_message(u["message"])
        elif "callback_query" in u:
            on_callback(u["callback_query"])
        elif "my_chat_member" in u:
            remember_chat(u["my_chat_member"]["chat"])
            save_state()
    except Exception as e:
        log("update error:", e)
        traceback.print_exc()


def poll_telegram():
    while True:
        try:
            r = tg("getUpdates", offset=STATE.get("offset", 0), timeout=50,
                   allowed_updates=["message", "callback_query", "my_chat_member"])
            if not r.get("ok"):
                time.sleep(3)
                continue
            for u in r.get("result", []):
                STATE["offset"] = u["update_id"] + 1
                POOL.submit(handle_update, u)
            if r.get("result"):
                save_state()
        except Exception as e:
            log("poll error:", e)
            time.sleep(5)


# ------------------------------------------------------------- уведомления

def send_movie_video(chat_id, cm_movie_id):
    fn = MOVIE_VIDEOS.get(int(cm_movie_id))
    if fn:
        send_video(chat_id, fn, T("video_caption"))


def notify(sub, fresh, first=False):
    chat_id = sub["chat_id"]
    text = T("notify", card=card(sub["title"], sub["cinema"], fresh))
    kb = []
    vb = video_button(sub)
    if vb:
        kb.append(vb)
    kb.append([{"text": T("btn_off_notify"),
                "callback_data": "off%s%s" % (SEP, sub["id"])}])
    if sub.get("poster") and first:
        send_photo(chat_id, sub["poster"], text, kb)
    else:
        send(chat_id, text, kb)

    who = mentions(chat_id)
    send(chat_id, random.choice(texts.phrases("invites")) + ("\n\n" + who if who else ""))
    lines = ["%s · %s · %s" % (d_short(s["date"]), s.get("hall") or "", s["time"])
             for s in sorted(fresh, key=lambda s: (s["date"], s["time"]))[:6]]
    phone_event(sub, "sessions", when="\n".join(lines), count=len(fresh),
                url=session_url(sub, fresh[0]) or "")


def remind(sub, ss):
    chat_id = sub["chat_id"]
    send(chat_id, random.choice(texts.phrases("reminds")) + "\n\n"
         + card(sub["title"], sub["cinema"], ss, with_free=False))
    who = mentions(chat_id)
    if who:
        send(chat_id, who)


def watch_once(fresh_fetch=True):
    """Один проход по подпискам. fresh_fetch=False — сеансы уже скачаны
    заранее (на Vercel это делается до замка, чтобы не держать его зря)."""
    for sub in list(STATE["subs"].values()):
        m = sub_movie(sub)
        if fresh_fetch:
            drop_sessions(m, sub["src"])
        try:
            ss = sessions(m, sub["src"])
        except Exception as e:
            log("сеансы %s: %s" % (sub["title"], e))
            continue
        matched = [s for s in ss if sub_matches(sub, s)]
        if not matched:
            continue
        seen = set(sub.get("seen") or [])
        fresh = [s for s in matched if s["sid"] not in seen]
        if fresh:
            log("новые сеансы %s: %d" % (sub["title"], len(fresh)))
            with _lock:
                sub["seen"] = [s["sid"] for s in matched]
                sub["reminders"] = 0
                sub["last_remind"] = time.time()
            save_state()
            notify(sub, fresh, first=not seen)
            if booking_ready(sub):
                hold = sub.get("hold")
                if not hold:
                    do_booking(sub)
                else:
                    # бронь уже есть: переезжаем, только если новый сеанс
                    # ближе к желаемому времени, и старую бронь снимаем
                    best = find_session(sub)
                    if best and best["sid"] != hold.get("sid"):
                        do_booking(sub, force=True)
        elif (sub.get("last_remind") and not sub.get("hold")
              and sub.get("reminders", 0) < MAX_REMINDERS
              and time.time() - sub["last_remind"] >= REMIND_SECONDS):
            with _lock:
                sub["reminders"] = sub.get("reminders", 0) + 1
                sub["last_remind"] = time.time()
            save_state()
            remind(sub, matched)


def watch_loop():
    while True:
        try:
            watch_once()
        except Exception as e:
            log("watch error:", e)
            traceback.print_exc()
        time.sleep(POLL_SECONDS)


# ------------------------------------------------------------- автобронь

TOKEN_CM = {"v": None}


def cm_login():
    if CM_LOGIN and CM_PASSWORD and not TOKEN_CM["v"]:
        try:
            TOKEN_CM["v"] = cm.login(CM_LOGIN, CM_PASSWORD)
            log("вошёл на cinematica.uz как", CM_LOGIN)
        except Exception as e:
            log("не смог войти на cinematica.uz:", e)


def find_session(sub):
    """Сеанс под бронь. Есть ориентир — берём ближайший к нему по времени,
    иначе самый ранний из подходящих."""
    m = sub_movie(sub)
    drop_sessions(m, sub["src"])
    mine = [s for s in sessions(m, sub["src"]) if sub_matches(sub, s)]
    if not mine:
        return None
    want = sub.get("want_time")
    if want:
        # ночной сеанс (00:30) — продолжение вечера, а не утро
        night = lambda t: minutes(t) + (24 * 60 if minutes(t) < 5 * 60 else 0)
        mine.sort(key=lambda s: (abs(night(s["time"]) - night(want)), night(s["time"])))
    else:
        mine.sort(key=lambda s: s["time"])
    return mine[0]


def session_url(sub, s):
    """Страница выбора мест на cinematica.uz — тот же адрес, что у сайта."""
    if s["src"] != "cm":
        return None
    pub = (sub.get("srcs") or {}).get("cm")
    r = s["raw"]
    if not pub:
        return None
    return "https://cinematica.uz/movies/%s/%s/%s/%s/%s/" % (
        pub, r["cinema_id"], r["hall_id"], r["movie_id"], r["id"])


def pay_url(form):
    """Ссылка на страничку оплаты бота — если она вообще видна снаружи."""
    order = ((form or {}).get("params") or {}).get("orderid")
    if not PUBLIC_URL or not order:
        return None
    return "%s/pay/%s" % (PUBLIC_URL, order)


# CINEMATICA даёт не больше 6 мест в одном заказе — компанию больше
# бот оформляет несколькими заказами на соседние места
MAX_PER_ORDER = int(os.environ.get("MAX_PER_ORDER", "6"))


def hold_parts(hold):
    """Заказы брони. Старые брони без parts — один заказ."""
    if not hold:
        return []
    return hold.get("parts") or [{"payment_id": hold["payment_id"], "url": hold.get("url"),
                                  "form": hold.get("form"), "seats": hold.get("seats"),
                                  "total": hold.get("total"), "count": None}]


def split_seats(picked, limit=MAX_PER_ORDER):
    """7 мест -> 4 + 3, 10 -> 5 + 5: поровну и по порядку, соседи вместе."""
    n = len(picked)
    k = max(1, -(-n // limit))
    sizes = [n // k + (1 if i < n % k else 0) for i in range(k)]
    out, i = [], 0
    for size in sizes:
        out.append(picked[i:i + size])
        i += size
    return out


def find_hold(order_id):
    """Бронь по номеру заказа — этим ключом открывается страничка оплаты."""
    for sub in list(STATE["subs"].values()):
        for part in hold_parts(sub.get("hold")):
            form = part.get("form") or {}
            if (form.get("params") or {}).get("orderid") == order_id:
                return {"url": form.get("url"), "params": form.get("params"),
                        "title": sub.get("title") or "Оплата брони",
                        "note": "%s · %s" % (part.get("seats") or "",
                                             sub.get("cinema") or "")}
    return None


def release_hold(sub):
    """Снимает текущую бронь, чтобы места не висели зря. True — сайт подтвердил."""
    hold = sub.get("hold")
    if not hold:
        return True
    if hold.get("src") == "gt":
        try:
            return bool(gt.cancel_order(hold["payment_id"], BOOK_PHONE))
        except Exception as e:
            log("не снял бронь %s: %s" % (hold.get("payment_id"), e))
            return False
    ok = True
    for part in hold_parts(hold):
        try:
            cm.cancel(part["payment_id"], token=TOKEN_CM["v"])
        except Exception as e:
            log("не снял бронь %s: %s" % (part["payment_id"], e))
            ok = False
    return ok


def pay_keyboard(sub, s, link):
    """Кнопки под бронью. У CINEMATICA оплата пока капризная, поэтому рядом
    лежит запасной ход: снять бронь и купить те же места руками на сайте."""
    parts = hold_parts(sub.get("hold"))
    if len(parts) > 1:
        kb = [[{"text": "%s %d/%d · %s" % (T("btn_pay"), n, len(parts), p.get("seats")),
                "url": p["url"]}] for n, p in enumerate(parts, 1)]
    else:
        kb = [[{"text": T("btn_pay"), "url": link}]]
    site = session_url(sub, s)
    if site:
        kb.append([{"text": T("btn_release"),
                    "callback_data": "free%s%s" % (SEP, sub["id"])}])
    kb.append([{"text": T("btn_paid"), "callback_data": "paid%s%s" % (SEP, sub["id"])},
               {"text": T("btn_again"), "callback_data": "again%s%s" % (SEP, sub["id"])}])
    return kb


def do_booking(sub, force=False):
    chat_id = sub["chat_id"]
    try:
        if not BOOK_PHONE or not booking_ready(sub):
            return
        s = find_session(sub)
        if not s:
            return
        raw = s["raw"]
        if s["src"] == "cm" and raw.get("disable_sales"):
            send(chat_id, T("sales_closed"))
            return
        if sub.get("hold") and force:
            release_hold(sub)

        data = cat.scheme(s)
        rows_pref, center = anchor_for(s.get("hall"), s["src"])
        picked = cm.pick_seats(data, sub["seats"], rows_pref, center)
        if not picked:
            send(chat_id, T("no_seats", count=sub["seats"]))
            return

        form = None
        parts = None
        if s["src"] == "cm":
            parts = []
            try:
                for chunk in split_seats(picked):
                    pid, plink, pform = cm.book(raw["cinema_id"], raw["hall_id"], raw["id"],
                                                chunk, BOOK_PHONE, BOOK_EMAIL or None,
                                                token=TOKEN_CM["v"])
                    # у CINEMATICA оплата начинается с формы — ведём на страничку бота
                    parts.append({"payment_id": pid, "url": pay_url(pform) or plink,
                                  "form": pform, "seats": cm.seats_text(chunk),
                                  "count": len(chunk),
                                  "total": cat._money(sum(float(x.get("price") or 0)
                                                          for x in chunk))})
            except Exception:
                # половина компании без мест никому не нужна — снимаем всё
                for part in parts:
                    try:
                        cm.cancel(part["payment_id"], token=TOKEN_CM["v"])
                    except Exception as e:
                        log("не снял бронь %s: %s" % (part["payment_id"], e))
                raise
            pid, link, form = parts[0]["payment_id"], parts[0]["url"], parts[0]["form"]
            deadline = None
        else:
            pid, link, deadline = gt.order(
                raw["seance_id"], raw["cinema_id"], data.get("release_id"),
                picked, BOOK_PHONE, BOOK_EMAIL)
        with _lock:
            sub["hold"] = {"payment_id": pid, "url": link, "ts": time.time(),
                           "src": s["src"], "deadline": deadline,
                           "seats": cm.seats_text(picked),
                           "form": form, "sid": s["sid"], "parts": parts,
                           "when": "%s · %s · %s" % (s["hall"], d_long(s["date"]), s["time"])}
        save_state()

        total = sum(float(p.get("price") or 0) for p in picked)
        with _lock:
            sub["hold"]["total"] = cat._money(total)
        edge = "" if cm.is_central(data, picked) else T("booked_edge")
        if parts and len(parts) > 1:
            edge += T("booked_split", count=len(parts), limit=MAX_PER_ORDER)
        send(chat_id,
             T("booked", title=esc(sub["title"]), cinema=esc(s["cinema"]),
               hall=esc(s["hall"]), date=esc(d_long(s["date"])), time=s["time"],
               seats=esc(cm.seats_text(picked)), total=esc(cat._money(total)),
               edge=edge),
             pay_keyboard(sub, s, link))
        log("бронь %s: %s" % (sub["title"], cm.seats_text(picked)))
        phone_event(sub, "booked", renew=bool(force), url=link,
                    when=sub["hold"]["when"], seats=sub["hold"]["seats"],
                    total=sub["hold"]["total"],
                    pays=[{"url": p["url"], "seats": p["seats"], "total": p["total"]}
                          for p in hold_parts(sub["hold"])],
                    until=int(time.time() + hold_ttl(sub["hold"])))
    except Exception as e:
        log("booking error:", e)
        send(chat_id, T("booking_failed", error=esc(e)))


# Числовые коды статуса заказа gtickets в открытом виде не описаны.
# Основной сигнал — кнопка «Я оплатил»; коды логируются, чтобы уточнить.
PAID_ORDER_STATUS = {2, 3}


def _looks_paid(st):
    if not isinstance(st, dict) or st.get("result") != 0:
        return False
    for k in ("paid", "is_paid", "success", "confirmed"):
        if st.get(k) is True:
            return True
    return str(st.get("status") or st.get("state") or "").lower() in (
        "paid", "success", "ok", "completed", "confirmed")


def hold_ttl(hold):
    """Сколько бронь ещё живёт. gtickets сам присылает срок, у cinematica — 10 минут."""
    dl = hold.get("deadline")
    if dl:
        try:
            end = datetime.strptime(dl[:19], "%Y-%m-%dT%H:%M:%S")
            return (end - datetime.utcnow()).total_seconds()
        except Exception:
            pass
    return HOLD_SECONDS - (time.time() - hold["ts"])


def booking_once():
    """Один проход по броням: оплачена — поздравить, остывает — перебронировать."""
    for sub in list(STATE["subs"].values()):
        hold = sub.get("hold")
        if not hold or not booking_ready(sub):
            continue
        try:
            if hold.get("src") == "gt":
                st = gt.order_status(hold["payment_id"])
                paid = isinstance(st, int) and st in PAID_ORDER_STATUS
                if st is not None:
                    log("статус заказа %s: %s" % (hold["payment_id"], st))
            else:
                parts = hold_parts(hold)
                done = [p for p in parts if _looks_paid(
                    cm.payment_status(p["payment_id"], token=TOKEN_CM["v"]))]
                paid = len(done) == len(parts)
                if done and not paid:
                    # часть компании оплатила: её места остаются, остальное
                    # бронь продолжает держать и продлевать
                    rest = [p for p in parts if p not in done]
                    with _lock:
                        hold["parts"] = rest
                        hold["payment_id"], hold["url"], hold["form"] = (
                            rest[0]["payment_id"], rest[0]["url"], rest[0]["form"])
                        hold["seats"] = "; ".join(p["seats"] for p in rest)
                        sub["seats"] = sum(p.get("count") or 0 for p in rest) or sub["seats"]
                    save_state()
                    send(sub["chat_id"], T("paid_part",
                                           paid=esc("; ".join(p["seats"] for p in done)),
                                           rest=esc(hold["seats"])),
                         [[{"text": "%s · %s" % (T("btn_pay"), p["seats"]), "url": p["url"]}]
                          for p in rest])
                    phone_event(sub, "booked", renew=True, url=rest[0]["url"],
                                when=hold.get("when") or "", seats=hold["seats"],
                                total="", until=int(time.time() + hold_ttl(hold)),
                                pays=[{"url": p["url"], "seats": p["seats"],
                                       "total": p.get("total") or ""} for p in rest])
        except Exception as e:
            log("статус оплаты %s: %s" % (sub["title"], e))
            paid = False
        if paid:
            with _lock:
                sub["hold"] = None
                sub["seats"] = None
            save_state()
            send(sub["chat_id"], T("paid_auto"))
            phone_event(sub, "clear")
            continue
        if hold_ttl(hold) <= HOLD_RENEW_SECONDS:
            log("бронь остыла, повторяю:", sub["title"])
            do_booking(sub, force=True)


def booking_loop():
    while True:
        try:
            booking_once()
        except Exception as e:
            log("booking loop:", e)
        time.sleep(20)


# --------------------------------------------------------- Vercel: точки входа

def run_tick():
    """Ежеминутная работа на Vercel: брони и новые сеансы.

    Сайты кинотеатров опрашиваются до замка — это самая долгая часть,
    и нажатия кнопок не должны её ждать."""
    load_state()
    subs = list(STATE["subs"].values())
    if not subs:
        return "подписок нет"

    def fetch(sub):
        m = sub_movie(sub)
        drop_sessions(m, sub["src"])
        try:
            sessions(m, sub["src"])
        except Exception as e:
            log("сеансы %s: %s" % (sub["title"], e))

    list(POOL.map(fetch, subs))
    if halls_stale():
        try:
            build_hall_index()
        except Exception as e:
            log("индекс залов:", e)
    try:
        with locked_state(wait=20):
            try:
                booking_once()
            except Exception as e:
                log("booking:", e)
                traceback.print_exc()
            try:
                watch_once(fresh_fetch=False)
            except Exception as e:
                log("watch:", e)
                traceback.print_exc()
    except Busy:
        return "замок занят, следующая проверка через минуту"
    return "подписок: %d" % len(subs)


def run_update(u):
    """Апдейт из webhook Telegram. Busy — пусть Telegram пришлёт ещё раз."""
    with locked_state(wait=45):
        handle_update(u)


def text_sample(key, value=None):
    """Пример блока целиком — как его увидит пользователь (для «прислать мне»)."""
    item = next(i for i in texts.catalog() if i["key"] == key)
    val = item["value"] if value is None else value
    fill = lambda t, vs: texts._VAR.sub(
        lambda m: str(vs.get(m.group(1), m.group(0))), t)
    if item["kind"] == "button":
        parent = next(i for i in texts.catalog() if i["key"] == item["parent"])
        body = fill(parent["value"], parent["vars"])
        if parent["frame"]:
            body = parent["frame"].replace("{@}", body)
        return body, item["parent"], {key: val}
    if item["kind"] == "list":
        lines = [x for x in val.split("\n") if x.strip()]
        body = "\n\n".join("• " + x for x in lines)
        return item["frame"].replace("{@}", body) if item["frame"] else body, key, {}
    body = fill(val, item["vars"])
    if item["frame"]:
        body = item["frame"].replace("{@}", body)
    return body, key, {}


def send_text_sample(chat_id, key, value=None):
    body, holder, labels = text_sample(key, value)
    item = next(i for i in texts.catalog() if i["key"] == holder)
    label = lambda k: labels.get(k) or T(k)
    note = "🧪 <i>Пример блока «%s»</i>\n\n" % esc(
        next(i for i in texts.catalog() if i["key"] == key)["title"])
    if item.get("menu"):
        # нижнее меню показываем кнопками под сообщением: настоящее меню
        # в чате не должно меняться, пока правка не сохранена
        note += "<i>Кнопки ниже — так будет выглядеть нижнее меню.</i>\n\n"
        rows = [list(r) for r in item["menu"]]
    else:
        rows = list(item.get("kb") or [])
    extra = [k for k in labels if k not in sum(rows, [])]
    if extra:
        rows.append(extra)            # кнопка, которая видна не всегда (например, IMAX)
    kb = [[{"text": label(k), "callback_data": "noop"} for k in row] for row in rows]
    return bool(send(chat_id, note + body, kb or None))


# ------------------------------------------------------------ телефон-будильник
#
# Приложение на Android раз в несколько секунд забирает «ящик» владельца:
# события (бронь поставлена, появились сеансы, бронь снята) и текущие брони.
# Один GET в Redis на опрос — чтобы уложиться в бесплатный тариф Upstash.

KV_BOX = "sessionspy:box:%s"
KV_PAIR = "sessionspy:pair:%s"
KV_SEEN = "sessionspy:seen:%s"
APP_REPO = os.environ.get("APP_REPO", "Umarkhn1/telegrambots").strip()
APP_TAG = "sessionspy-app-"
PAIR_TTL = 15 * 60


def _device_key():
    secret = (os.environ.get("DEVICE_SECRET") or os.environ.get("WORK_SECRET") or "").strip()
    return hmac.new(secret.encode(), b"sessionspy-device", hashlib.sha256).digest() if secret else None


def device_token(user):
    key = _device_key()
    sig = hmac.new(key, str(user).encode(), hashlib.sha256).hexdigest()[:40]
    return "%s.%s" % (user, sig)


def token_user(token):
    """Владелец по токену телефона или None. Подпись — HMAC, базы не нужно."""
    key = _device_key()
    if not key or not token or "." not in token:
        return None
    user, sig = token.rsplit(".", 1)
    want = hmac.new(key, user.encode(), hashlib.sha256).hexdigest()[:40]
    if not hmac.compare_digest(sig, want):
        return None
    try:
        return int(user)
    except ValueError:
        return None


def holds_of(user):
    out = []
    for sub in STATE["subs"].values():
        hold = sub.get("hold")
        if not hold or str(sub.get("owner")) != str(user):
            continue
        out.append({"sub": sub["id"], "title": sub["title"],
                    "cinema": sub.get("cinema") or "",
                    "when": hold.get("when") or "", "seats": hold.get("seats") or "",
                    "total": hold.get("total") or "", "url": hold.get("url") or "",
                    "pays": [{"url": p.get("url"), "seats": p.get("seats"),
                              "total": p.get("total") or ""} for p in hold_parts(hold)],
                    "until": int(time.time() + max(0, hold_ttl(hold)))})
    return out


def phone_push(user, ev):
    """Кладёт событие в ящик телефона. Ошибка Redis боту не мешает."""
    if not SERVERLESS or not user or not _device_key():
        return
    key = KV_BOX % user
    try:
        raw = kv("GET", key)
        box = json.loads(raw) if raw else {"seq": 0, "events": []}
        box["seq"] = int(box.get("seq") or 0) + 1
        ev = dict(ev, id=box["seq"], ts=int(time.time()))
        box["events"] = (box.get("events") or [])[-19:] + [ev]
        box["holds"] = holds_of(user)
        kv("SET", key, json.dumps(box, ensure_ascii=False))
    except Exception as e:
        log("телефон: событие не записано:", e)


def phone_event(sub, kind, **extra):
    user = sub.get("owner") or (sub["chat_id"] if int(sub["chat_id"]) > 0 else None)
    ev = {"kind": kind, "sub": sub["id"], "title": sub["title"],
          "cinema": sub.get("cinema") or ""}
    ev.update(extra)
    phone_push(user, ev)


def phone_box(token, after=0, beat=False):
    user = token_user(token)
    if not user:
        return None
    raw = kv("GET", KV_BOX % user)
    box = json.loads(raw) if raw else {"seq": 0, "events": [], "holds": []}
    if beat:
        try:
            kv("SET", KV_SEEN % user, int(time.time()))
        except Exception:
            pass
    now = int(time.time())
    return {"seq": box.get("seq", 0), "now": now,
            "events": [e for e in box.get("events") or [] if e.get("id", 0) > after],
            "holds": [h for h in box.get("holds") or [] if h.get("until", 0) > now]}


def phone_pair(code, name):
    """Код из /phone -> токен телефона."""
    code = re.sub(r"\D", "", str(code or ""))
    if len(code) != 6 or not _device_key():
        return None
    user = kv("GET", KV_PAIR % code)
    if not user:
        return None
    kv("DEL", KV_PAIR % code)
    user = int(user)
    raw = kv("GET", KV_BOX % user)
    seq = (json.loads(raw).get("seq") or 0) if raw else 0
    send(user, T("phone_paired", name=esc(name or "телефон")))
    return {"token": device_token(user), "seq": seq}


def phone_test(user):
    phone_push(user, {"kind": "test", "sub": "", "title": "Так зазвонит, когда бот забронирует места",
                      "cinema": ""})


def _tg_upload(method, field, filename, blob, mime, fields):
    boundary = "----sessionspy%d" % random.getrandbits(48)
    parts = []
    for key, val in fields.items():
        parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"\r\n\r\n%s\r\n'
                      % (boundary, key, val)).encode("utf-8"))
    parts.append(('--%s\r\nContent-Disposition: form-data; name="%s"; '
                  'filename="%s"\r\nContent-Type: %s\r\n\r\n'
                  % (boundary, field, filename, mime)).encode("utf-8"))
    parts.append(blob)
    parts.append(("\r\n--%s--\r\n" % boundary).encode("utf-8"))
    r = _tg_session().post(
        API + method, data=b"".join(parts),
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary},
        timeout=(6, 180))
    return json.loads(r.content.decode("utf-8"))


def latest_app():
    """Последний выпуск приложения на GitHub: (тег, ссылка на apk) или None."""
    r = requests.get("https://api.github.com/repos/%s/releases?per_page=30" % APP_REPO,
                     headers={"Accept": "application/vnd.github+json"}, timeout=15)
    for rel in r.json() if r.ok else []:
        if not str(rel.get("tag_name", "")).startswith(APP_TAG) or rel.get("draft"):
            continue
        for a in rel.get("assets") or []:
            if a.get("name", "").endswith(".apk"):
                return rel["tag_name"], a["browser_download_url"]
    return None


def send_app(chat_id):
    """APK в чат: первый раз файлом с GitHub, дальше по file_id."""
    try:
        rel = latest_app()
    except Exception as e:
        log("выпуск приложения:", e)
        rel = None
    cached = STATE.get("apk") or {}
    if not rel and not cached.get("file_id"):
        send(chat_id, "Сборки приложения пока нет.")
        return
    tag = rel[0] if rel else cached.get("tag")
    caption = "📱 SessionSpy · %s" % tag.replace(APP_TAG, "")
    if cached.get("tag") == tag and cached.get("file_id"):
        if tg("sendDocument", chat_id=chat_id, document=cached["file_id"],
              caption=caption).get("ok"):
            return
    try:
        blob = requests.get(rel[1], timeout=60).content
        res = _tg_upload("sendDocument", "document", "SessionSpy.apk", blob,
                         "application/vnd.android.package-archive",
                         {"chat_id": str(chat_id), "caption": caption})
        fid = ((res.get("result") or {}).get("document") or {}).get("file_id")
        if fid:
            with _lock:
                STATE["apk"] = {"tag": tag, "file_id": fid}
            save_state()
    except Exception as e:
        log("отправка apk:", e)
        send(chat_id, "Не смог отправить приложение: %s" % esc(e))


def cmd_phone(chat_id, user_id):
    if not SERVERLESS or not _device_key():
        send(chat_id, "Телефон-будильник работает только в версии на Vercel.")
        return
    code = "%06d" % secrets.randbelow(10 ** 6)
    kv("SET", KV_PAIR % code, user_id, "EX", PAIR_TTL)
    seen = kv("GET", KV_SEEN % user_id)
    status = (T("phone_online", ago=esc(_ago(int(seen)))) if seen else T("phone_never"))
    kb = []
    if PUBLIC_URL:
        kb.append([{"text": T("btn_phone_pair"),
                    "url": "%s/app/?code=%s" % (PUBLIC_URL, code)}])
    send(chat_id, T("phone", code="%s %s" % (code[:3], code[3:]), status=status), kb)
    send_app(chat_id)


def _ago(ts):
    d = max(0, int(time.time()) - ts)
    if d < 90:
        return "%d с назад" % d
    if d < 5400:
        return "%d мин назад" % (d // 60)
    return "%d ч назад" % (d // 3600)


def sub_paid(sub):
    with _lock:
        sub["hold"] = None
        sub["seats"] = None
    save_state()
    send(sub["chat_id"], T("paid_manual"))
    phone_event(sub, "clear")


def sub_release(sub):
    """Снять бронь по кнопке: в Telegram или с телефона."""
    seats = (sub.get("hold") or {}).get("seats") or ""
    s = find_session(sub)
    ok = release_hold(sub)
    with _lock:
        sub["hold"] = None
    save_state()
    phone_event(sub, "clear")
    if not ok:
        send(sub["chat_id"], T("release_failed", seats=esc(seats)))
        return False
    link = session_url(sub, s) if s else None
    send(sub["chat_id"], T("released", seats=esc(seats)),
         [[{"text": T("btn_open_session"), "url": link}]] if link else None)
    return True


def phone_act(token, action, sub_id):
    """Кнопки приложения. Возвращает (код, текст)."""
    user = token_user(token)
    if not user:
        return 403, "телефон не привязан"
    with locked_state(wait=45):
        sub = STATE["subs"].get(str(sub_id))
        if not sub or str(sub.get("owner")) != str(user):
            return 404, "бронь уже снята"
        if action == "paid":
            sub_paid(sub)
            return 200, "оплата отмечена"
        if action == "release":
            return (200, "бронь снята") if sub_release(sub) else (502, "сайт не снял бронь")
        if action == "again":
            do_booking(sub, True)
            return 200, "бронь обновлена"
    return 400, "неизвестное действие"


def pay_hold(order_id):
    """Бронь для странички оплаты — только чтение, без замка."""
    load_state()
    return find_hold(order_id)


# ---------------------------------------------------------------------- main

def selftest():
    for kind in ("t", "s"):
        lst = cat.movies(kind)
        print("%s: %d фильмов" % ("сегодня" if kind == "t" else "скоро", len(lst)))
    m = next(x for x in cat.movies("t") if len(x["src"]) > 1)
    ss = cat.sessions(m)
    print("\n%s — %d сеансов, площадки:" % (m["title"], len(ss)))
    for v in cat.venues(ss):
        print("   ", v["title"])
    v = cat.venues(ss)[0]
    print()
    print(card(m["title"], v["title"],
               [s for s in ss if s["cinema_id"] == v["cinema_id"]][:6]))


def warmup():
    """Прогрев на старте: афиша ложится в кэш, соединения к сайтам
    открываются заранее — первое нажатие не ждёт рукопожатия TLS."""
    try:
        cat.tashkent_cinemas()
        for kind in ("t", "s"):
            log("прогрев %s: %d фильмов" % (kind, len(movies(kind))))
        idx = build_hall_index()
        log("индекс залов: %d кинотеатров, %d залов"
            % (len(idx), sum(len(v) for v in idx.values())))
    except Exception as e:
        log("прогрев не удался:", e)


def main():
    if "--selftest" in sys.argv:
        selftest()
        return
    if not TOKEN:
        print("Нет BOT_TOKEN в .env")
        return
    load_state()
    me = tg("getMe").get("result") or {}
    log("бот запущен: @%s" % me.get("username"))
    register_commands()
    cm_login()
    try:
        web.serve(find_hold, WEB_PORT)
        log("страничка оплаты на порту %d%s"
            % (WEB_PORT, " → " + PUBLIC_URL if PUBLIC_URL else
               " (PUBLIC_URL не задан — снаружи не видна)"))
    except Exception as e:
        log("страничку оплаты не поднял:", e)
    POOL.submit(warmup)
    threading.Thread(target=watch_loop, daemon=True).start()
    threading.Thread(target=booking_loop, daemon=True).start()
    poll_telegram()


if __name__ == "__main__":
    main()
