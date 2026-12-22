"""Rejam Mini App uchun HTTP API (bot jarayoni ichida ishlaydi)."""
import hashlib
import hmac
import json
import logging
import time
from datetime import timedelta
from urllib.parse import parse_qsl

from aiohttp import web

B = None  # bot moduli start_api orqali beriladi


def verify_init_data(init_data: str, token: str):
    """Telegram WebApp initData imzosini tekshiradi. To'g'ri bo'lsa user dict qaytaradi."""
    try:
        pairs = dict(parse_qsl(init_data, keep_blank_values=True))
        h = pairs.pop("hash", "")
        check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, h):
            return None
        if time.time() - int(pairs.get("auth_date", "0")) > 7 * 24 * 3600:
            return None
        return json.loads(pairs.get("user", "{}")) or None
    except Exception:
        return None


def state(uid: int):
    d = B.today()
    tomorrow = (B.now().date() + timedelta(days=1)).isoformat()
    u = B.user(uid)
    hs = [{"id": h["id"], "title": h["title"], "remind": h["remind"],
           "done": B.habit_done(h["id"], d), "streak": B.streak(h["id"])} for h in B.habits(uid)]
    def tl(day):
        return [{"id": t["id"], "title": t["title"], "remind": t["remind"], "done": bool(t["done"])}
                for t in B.tasks(uid, day)]
    week = []
    names = ["Du", "Se", "Cho", "Pa", "Ju", "Sha", "Ya"]
    for i in range(6, -1, -1):
        day = B.now().date() - timedelta(days=i)
        dn, tot = B.day_stats(uid, day.isoformat())
        week.append({"day": names[day.weekday()], "date": day.strftime("%d.%m"), "done": dn, "total": tot})
    return {
        "today": d, "date": B.now().strftime("%d.%m.%Y"),
        "weekday": names[B.now().weekday()],
        "habits": hs, "tasks": tl(d), "tomorrow": tl(tomorrow), "week": week,
        "settings": {"morning": u["morning"], "evening": u["evening"], "notify": bool(u["notify"]), "tips": bool(u["tips"])},
        "templates": [{"key": k, "name": v[0], "items": [t for t, _ in v[1]]} for k, v in B.TEMPLATES.items()],
    }


def make_app(bot, token: str):
    app = web.Application(client_max_size=64 * 1024)

    async def auth(request):
        data = request.headers.get("X-Init-Data", "")
        u = verify_init_data(data, token)
        if not u or "id" not in u:
            raise web.HTTPUnauthorized(text=json.dumps({"error": "auth"}), content_type="application/json")
        uid = int(u["id"])
        B.DB.execute("INSERT OR IGNORE INTO users(id, name, created) VALUES(?,?,?)",
                     (uid, (u.get("first_name", "") + " " + u.get("last_name", "")).strip(), B.today()))
        row = B.DB.execute("SELECT subscribed FROM users WHERE id=?", (uid,)).fetchone()
        if B.CHANNEL and not row["subscribed"]:
            if str(uid) == B.ADMIN_ID or await B.is_member(bot, uid):
                B.DB.execute("UPDATE users SET subscribed=1 WHERE id=?", (uid,))
            else:
                B.DB.commit()
                raise web.HTTPForbidden(text=json.dumps({"error": "sub", "channel": B.CHANNEL}),
                                        content_type="application/json")
        B.DB.commit()
        return uid

    async def body(request):
        try:
            return await request.json()
        except Exception:
            return {}

    def ok(uid):
        return web.json_response(state(uid))

    async def get_state(request):
        return ok(await auth(request))

    async def habit_toggle(request):
        uid = await auth(request)
        hid = int((await body(request)).get("id", 0))
        if B.DB.execute("SELECT 1 FROM habits WHERE id=? AND user_id=?", (hid, uid)).fetchone():
            d = B.today()
            if B.habit_done(hid, d):
                B.DB.execute("DELETE FROM habit_log WHERE habit_id=? AND day=?", (hid, d))
            else:
                B.DB.execute("INSERT OR IGNORE INTO habit_log VALUES(?,?)", (hid, d))
            B.DB.commit()
        return ok(uid)

    async def habit_add(request):
        uid = await auth(request)
        b = await body(request)
        title = str(b.get("title", "")).strip()[:80]
        remind = B.valid_time(str(b.get("remind") or "")) if b.get("remind") else None
        if title:
            B.DB.execute("INSERT INTO habits(user_id, title, remind, created) VALUES(?,?,?,?)",
                         (uid, title, remind, B.today()))
            B.DB.commit()
        return ok(uid)

    async def habit_update(request):
        uid = await auth(request)
        b = await body(request)
        remind = B.valid_time(str(b.get("remind") or "")) if b.get("remind") else None
        B.DB.execute("UPDATE habits SET remind=? WHERE id=? AND user_id=?", (remind, int(b.get("id", 0)), uid))
        B.DB.commit()
        return ok(uid)

    async def habit_delete(request):
        uid = await auth(request)
        B.DB.execute("UPDATE habits SET active=0 WHERE id=? AND user_id=?", (int((await body(request)).get("id", 0)), uid))
        B.DB.commit()
        return ok(uid)

    async def template(request):
        uid = await auth(request)
        name, items = B.TEMPLATES.get(str((await body(request)).get("key", "")), (None, []))
        existing = {h["title"] for h in B.habits(uid)}
        for t, r in items:
            if t not in existing:
                B.DB.execute("INSERT INTO habits(user_id, title, remind, created) VALUES(?,?,?,?)", (uid, t, r, B.today()))
        B.DB.commit()
        return ok(uid)

    async def task_add(request):
        uid = await auth(request)
        b = await body(request)
        title = str(b.get("title", "")).strip()[:100]
        remind = B.valid_time(str(b.get("remind") or "")) if b.get("remind") else None
        if title and not remind:
            title, remind = B.split_time(title)
        day = (B.now().date() + timedelta(days=1 if b.get("tomorrow") else 0)).isoformat()
        if title:
            B.DB.execute("INSERT INTO tasks(user_id, day, title, remind) VALUES(?,?,?,?)", (uid, day, title, remind))
            B.DB.commit()
        return ok(uid)

    async def task_toggle(request):
        uid = await auth(request)
        B.DB.execute("UPDATE tasks SET done=1-done WHERE id=? AND user_id=?", (int((await body(request)).get("id", 0)), uid))
        B.DB.commit()
        return ok(uid)

    async def task_delete(request):
        uid = await auth(request)
        B.DB.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (int((await body(request)).get("id", 0)), uid))
        B.DB.commit()
        return ok(uid)

    async def settings(request):
        uid = await auth(request)
        b = await body(request)
        for k in ("morning", "evening"):
            if b.get(k):
                t = B.valid_time(str(b[k]))
                if t:
                    B.DB.execute(f"UPDATE users SET {k}=? WHERE id=?", (t, uid))
        if "tips" in b:
            B.DB.execute("UPDATE users SET tips=? WHERE id=?", (1 if b["tips"] else 0, uid))
        if "notify" in b:
            B.DB.execute("UPDATE users SET notify=? WHERE id=?", (1 if b["notify"] else 0, uid))
        B.DB.commit()
        return ok(uid)

    r = app.router
    r.add_get("/api/state", get_state)
    r.add_post("/api/habit/toggle", habit_toggle)
    r.add_post("/api/habit/add", habit_add)
    r.add_post("/api/habit/update", habit_update)
    r.add_post("/api/habit/delete", habit_delete)
    r.add_post("/api/template", template)
    r.add_post("/api/task/add", task_add)
    r.add_post("/api/task/toggle", task_toggle)
    r.add_post("/api/task/delete", task_delete)
    r.add_post("/api/settings", settings)
    return app


async def start_api(bot, token: str, mod, port: int = 8081):
    global B
    B = mod
    runner = web.AppRunner(make_app(bot, token))
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", port).start()
    logging.info("Mini App API: 127.0.0.1:%s", port)
