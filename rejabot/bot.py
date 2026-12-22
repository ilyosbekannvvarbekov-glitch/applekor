"""
Rejam — kunlik reja, odatlar, eslatmalar va hisobot boti.
Har bir foydalanuvchining ma'lumotlari alohida (SQLite).
"""
import asyncio
import logging
import os
import re
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, MenuButtonWebApp, Message, ReplyKeyboardMarkup,
                           ReplyKeyboardRemove, WebAppInfo, BotCommand)

BASE = Path(__file__).resolve().parent
TZ = ZoneInfo("Asia/Tashkent")
logging.basicConfig(level=logging.INFO)


def load_env():
    f = BASE / ".env"
    if not f.exists():
        return
    for line in f.read_text().splitlines():
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_env()
ADMIN_ID = os.environ.get("ADMIN_ID", "").strip()
CHANNEL = os.environ.get("CHANNEL", "@anvarbekhovI").strip()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://167-71-39-68.sslip.io/").strip()  # majburiy obuna kanali ("" = o'chiq)

# ================= Baza =================
DB = sqlite3.connect(BASE / "rejam.db")
DB.row_factory = sqlite3.Row
DB.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, created TEXT,
    morning TEXT DEFAULT '08:00', evening TEXT DEFAULT '21:30', notify INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS habits(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, title TEXT,
    remind TEXT, created TEXT, active INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS habit_log(habit_id INTEGER, day TEXT, PRIMARY KEY(habit_id, day));
CREATE TABLE IF NOT EXISTS fb_map(admin_msg INTEGER PRIMARY KEY, user_id INTEGER);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, day TEXT,
    title TEXT, done INTEGER DEFAULT 0);
""")
for _sql in ("ALTER TABLE users ADD COLUMN subscribed INTEGER DEFAULT 0",
             "ALTER TABLE tasks ADD COLUMN remind TEXT",
             "ALTER TABLE users ADD COLUMN tips INTEGER DEFAULT 1"):
    try:
        DB.execute(_sql)
    except sqlite3.OperationalError:
        pass
DB.commit()


def now() -> datetime:
    return datetime.now(TZ)


def today() -> str:
    return now().date().isoformat()


def ensure_user(u):
    DB.execute("INSERT OR IGNORE INTO users(id, name, created) VALUES(?,?,?)",
               (u.id, u.full_name, today()))
    DB.commit()


def user(uid):
    return DB.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def habits(uid):
    return DB.execute("SELECT * FROM habits WHERE user_id=? AND active=1 ORDER BY id", (uid,)).fetchall()


def habit_done(hid, day) -> bool:
    return DB.execute("SELECT 1 FROM habit_log WHERE habit_id=? AND day=?", (hid, day)).fetchone() is not None


def tasks(uid, day):
    return DB.execute("SELECT * FROM tasks WHERE user_id=? AND day=? ORDER BY id", (uid, day)).fetchall()


def streak(hid) -> int:
    d = now().date()
    if not habit_done(hid, d.isoformat()):
        d -= timedelta(days=1)
    n = 0
    while habit_done(hid, d.isoformat()):
        n += 1
        d -= timedelta(days=1)
    return n


def day_stats(uid, day: str):
    """(bajarilgan, jami) — o'sha kuni mavjud bo'lgan odatlar + o'sha kungi vazifalar."""
    hs = DB.execute("SELECT id FROM habits WHERE user_id=? AND active=1 AND created<=?", (uid, day)).fetchall()
    done = sum(habit_done(h["id"], day) for h in hs)
    ts = tasks(uid, day)
    done += sum(t["done"] for t in ts)
    return done, len(hs) + len(ts)


def tip_of_day() -> str:
    try:
        from tips import TIPS
    except Exception:
        return ""
    return TIPS[now().date().toordinal() % len(TIPS)] if TIPS else ""


def with_tip(u, text: str) -> str:
    t = tip_of_day() if u["tips"] else ""
    return text + (f"\n\n💡 <b>Kun maslahati:</b> {t}" if t else "")


def bar(done, total, width=10) -> str:
    if not total:
        return "▱" * width + " 0%"
    k = round(width * done / total)
    return "▰" * k + "▱" * (width - k) + f" {round(100 * done / total)}%"


# ================= Klaviaturalar =================
B_TODAY, B_ADD, B_HABITS, B_REPORT, B_SETTINGS, B_HELP = (
    "📋 Bugungi reja", "➕ Vazifa qo'shish", "🔁 Odatlarim", "📊 Hisobot", "⚙️ Sozlamalar", "❓ Yordam")
MENU = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
    [KeyboardButton(text=B_TODAY), KeyboardButton(text=B_ADD)],
    [KeyboardButton(text=B_HABITS), KeyboardButton(text=B_REPORT)],
    [KeyboardButton(text=B_SETTINGS), KeyboardButton(text=B_HELP)],
])
MENU_TEXTS = {B_TODAY, B_ADD, B_HABITS, B_REPORT, B_SETTINGS, B_HELP}
# Asosiy (qisqa) panel: qolgani mini ilovada
SHORT_MENU = ReplyKeyboardMarkup(resize_keyboard=True, is_persistent=True, keyboard=[
    [KeyboardButton(text=B_REPORT), KeyboardButton(text=B_SETTINGS), KeyboardButton(text=B_HELP)]])


def help_kb():
    rows = [[InlineKeyboardButton(text="✉️ Muallifga yozish", callback_data="fb")]]
    if WEBAPP_URL:
        rows.append([InlineKeyboardButton(text="📱 Ilovani ochish", web_app=WebAppInfo(url=WEBAPP_URL))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def app_kb():
    """Ilovani ochish tugmasi (inline)."""
    if not WEBAPP_URL:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="📱 Ilovani ochish", web_app=WebAppInfo(url=WEBAPP_URL))]])

TEMPLATES = {
    "topik": ("🇰🇷 TOPIK tayyorgarligi", [
        ("📚 20 ta yangi so'z (Anki)", "08:00"),
        ("🎧 Tinglash 30 daqiqa (듣기)", "13:00"),
        ("📖 O'qish testi 1 ta (읽기)", "19:00"),
        ("✍️ Yozish: 1 insho yoki 5 gap (쓰기)", "21:00"),
    ]),
    "sport": ("🏃 Sog'lik", [
        ("🚶 10 000 qadam", None),
        ("💧 2 litr suv", "11:00"),
        ("🏋️ 20 daqiqa mashq", "07:30"),
    ]),
    "kitob": ("📖 Kitobxonlik", [
        ("📖 20 bet kitob o'qish", "22:00"),
    ]),
}


def today_view(uid):
    d = today()
    hs, ts = habits(uid), tasks(uid, d)
    done, total = day_stats(uid, d)
    lines = [f"📋 <b>Bugungi reja</b> · {now().strftime('%d.%m.%Y')}", bar(done, total), ""]
    rows = []
    if hs:
        lines.append("<b>🔁 Odatlar</b>")
        for h in hs:
            ok = habit_done(h["id"], d)
            s = streak(h["id"])
            rows.append([InlineKeyboardButton(
                text=f"{'✅' if ok else '⬜'} {h['title']}" + (f"  🔥{s}" if s else ""),
                callback_data=f"h:{h['id']}")])
    if ts:
        rows.append([InlineKeyboardButton(text="— Vazifalar —", callback_data="noop")])
        for t in ts:
            rows.append([
                InlineKeyboardButton(text=f"{'✅' if t['done'] else '⬜'} {t['title']}" + (f" ⏰{t['remind']}" if t['remind'] and not t['done'] else ""), callback_data=f"t:{t['id']}"),
                InlineKeyboardButton(text="🗑", callback_data=f"td:{t['id']}"),
            ])
    if not hs and not ts:
        lines.append("Hozircha reja bo'sh.\n➕ <b>Vazifa qo'shish</b> yoki 🔁 <b>Odatlarim</b> → shablon tanlang.")
    else:
        lines.append(f"{done}/{total} bajarildi" + (" — 🎉 Barakalla, hammasi tayyor!" if total and done == total else ""))
    rows.append([InlineKeyboardButton(text="➕ Vazifa", callback_data="addtask"),
                 InlineKeyboardButton(text="🔄 Yangilash", callback_data="today")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def habits_view(uid):
    hs = habits(uid)
    lines = ["🔁 <b>Odatlarim</b>", "Har kuni takrorlanadigan ishlar. 🔥 — ketma-ket bajarilgan kunlar.", ""]
    rows = []
    for h in hs:
        s = streak(h["id"])
        lines.append(f"• {h['title']} — {'⏰ ' + h['remind'] if h['remind'] else 'eslatmasiz'}" + (f" · 🔥{s}" if s else ""))
        rows.append([InlineKeyboardButton(text=f"⚙️ {h['title']}", callback_data=f"hm:{h['id']}")])
    if not hs:
        lines.append("Hali odat yo'q. Shablondan boshlang yoki o'zingiz qo'shing 👇")
    rows.append([InlineKeyboardButton(text="➕ Odat qo'shish", callback_data="addhabit"),
                 InlineKeyboardButton(text="📦 Shablonlar", callback_data="tpl")])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)


def report_text(uid, days=7):
    end = now().date()
    names = ["Du", "Se", "Cho", "Pa", "Ju", "Sha", "Ya"]
    lines = [f"📊 <b>Oxirgi {days} kun</b>", ""]
    all_d = all_t = 0
    best = None
    worst = None
    for i in range(days - 1, -1, -1):
        d = end - timedelta(days=i)
        done, total = day_stats(uid, d.isoformat())
        all_d += done
        all_t += total
        pct = round(100 * done / total) if total else None
        lines.append(f"{names[d.weekday()]} {d.strftime('%d.%m')}  {bar(done, total, 7) if total else '— reja yo‘q'}")
        if pct is not None:
            if best is None or pct > best[1]:
                best = (d, pct)
            if worst is None or pct < worst[1]:
                worst = (d, pct)
    lines.append("")
    lines.append(f"Umumiy: <b>{all_d}/{all_t}</b> · {round(100 * all_d / all_t) if all_t else 0}%")
    if best and worst and best[1] != worst[1]:
        lines.append(f"💪 Eng yaxshi kun: {names[best[0].weekday()]} ({best[1]}%)")
        lines.append(f"⚠️ Eng zaif kun: {names[worst[0].weekday()]} ({worst[1]}%)")
    hs = habits(uid)
    if hs:
        lines.append("")
        lines.append("<b>🔥 Streaklar</b>")
        for h in hs:
            cnt = sum(habit_done(h["id"], (end - timedelta(days=i)).isoformat()) for i in range(days))
            lines.append(f"• {h['title']}: {cnt}/{days} kun · 🔥{streak(h['id'])}")
    if all_t:
        p = 100 * all_d / all_t
        lines.append("")
        lines.append("🏆 Ajoyib hafta, shu tempni saqlang!" if p >= 80 else
                     "👍 Yaxshi, lekin zaif kunlarga e'tibor bering." if p >= 50 else
                     "💡 Rejani kichikroq qiling: kam, lekin har kuni — eng yaxshi yo'l.")
    return "\n".join(lines)


def valid_time(s: str):
    s = s.strip().replace(".", ":")
    try:
        t = datetime.strptime(s, "%H:%M")
        return t.strftime("%H:%M")
    except ValueError:
        return None


# ================= Majburiy obuna =================
GATE_TEXT = ("👋 Botdan bepul foydalanish uchun avval kanalimizga obuna bo'ling:\n\n"
             "📢 {ch}\n\nObuna bo'lgach, <b>✅ Obuna bo'ldim</b> tugmasini bosing.")


def gate_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Kanalga o'tish", url=f"https://t.me/{CHANNEL.lstrip('@')}")],
        [InlineKeyboardButton(text="✅ Obuna bo'ldim", callback_data="checksub")]])


async def is_member(bot: Bot, uid: int) -> bool:
    if not CHANNEL:
        return True
    try:
        m = await bot.get_chat_member(CHANNEL, uid)
        return m.status in ("member", "administrator", "creator") or getattr(m, "is_member", False)
    except Exception as e:
        logging.warning("Obunani tekshirib bo'lmadi (bot kanalda adminmi?): %s", e)
        return True  # tekshirib bo'lmasa, foydalanuvchini to'xtatmaymiz


class SubGate:
    """Yumshoq variant: obuna faqat birinchi marta talab qilinadi."""
    async def __call__(self, handler, event, data):
        u = getattr(event, "from_user", None)
        if not u or not CHANNEL:
            return await handler(event, data)
        if isinstance(event, CallbackQuery) and event.data == "checksub":
            return await handler(event, data)
        row = DB.execute("SELECT subscribed FROM users WHERE id=?", (u.id,)).fetchone()
        if row and row["subscribed"]:
            return await handler(event, data)
        if str(u.id) == ADMIN_ID or await is_member(data["bot"], u.id):
            DB.execute("INSERT OR IGNORE INTO users(id, name, created) VALUES(?,?,?)", (u.id, u.full_name, today()))
            DB.execute("UPDATE users SET subscribed=1 WHERE id=?", (u.id,))
            DB.commit()
            return await handler(event, data)
        target = event.message if isinstance(event, CallbackQuery) else event
        await target.answer(GATE_TEXT.format(ch=CHANNEL), reply_markup=gate_kb())
        if isinstance(event, CallbackQuery):
            await event.answer()


TIME_RE = re.compile(r"(?:^|\s)(?:soat\s*)?([01]?\d|2[0-3])[:.]([0-5]\d)(?=\s|$|[,;])", re.I)


def split_time(text: str):
    """'Avtomaktab 15:00' -> ('Avtomaktab', '15:00')"""
    m = TIME_RE.search(text)
    if not m:
        return text.strip(), None
    t = f"{int(m.group(1)):02d}:{m.group(2)}"
    rest = (text[:m.start()] + " " + text[m.end():]).strip(" -—,;")
    rest = re.sub(r"\s+([,;])", r"\1", re.sub(r"\s{2,}", " ", rest))
    return (rest or text.strip()), t


# ================= Handlerlar =================
router = Router()


@router.callback_query(F.data == "checksub")
async def cb_checksub(c: CallbackQuery, bot: Bot, state: FSMContext):
    if await is_member(bot, c.from_user.id):
        ensure_user(c.from_user)
        DB.execute("UPDATE users SET subscribed=1 WHERE id=?", (c.from_user.id,))
        DB.commit()
        await c.message.delete()
        await c.message.answer(WELCOME.format(name=c.from_user.first_name or "do'stim"), reply_markup=app_kb())
        await c.answer("✅ Rahmat!")
    else:
        await c.answer("Hali obuna bo'lmagansiz. Avval kanalga obuna bo'ling 🙂", show_alert=True)


class AddTask(StatesGroup):
    text = State()


class AddHabit(StatesGroup):
    title = State()
    remind = State()


class SetTime(StatesGroup):
    value = State()


WELCOME = ("Assalomu alaykum, {name}! 👋\n\n<b>Rejam</b> — kunlik rejangiz va odatlaringizni nazorat qiluvchi yordamchi.\n\n"
           "📋 Har kuni reja tuzasiz va ✅ belgilaysiz\n🔁 Odatlar uchun 🔥 streak yig'iladi\n"
           "⏰ Belgilagan vaqtda eslataman\n📊 Har yakshanba haftalik hisobot\n\n"
           "👇 Boshlash uchun <b>📱 Ilovani ochish</b> tugmasini bosing va <b>Odatlar</b> bo'limidan shablon tanlang (masalan, TOPIK).\n\n"
           "Tez buyruqlar: /bugun · /hisobot · /yordam")

HELP = ("❓ <b>Qanday ishlatiladi</b>\n\n"
        "📱 <b>Ilova</b> — hamma narsa shu yerda: bugungi reja, odatlar, hisobot, sozlamalar. "
        "Pastdagi <b>📱 Rejam</b> tugmasi yoki «Ilovani ochish» orqali ochiladi.\n\n"
        "⏰ <b>Eslatmalar</b> shu chatga keladi — «✅ Bajardim» tugmasini bosing.\n\n"
        "Tez buyruqlar:\n/bugun — bugungi reja\n/hisobot — 7 kunlik natija\n/yordam — shu yordam\n\n"
        "✉️ Taklif, savol yoki xato bo'lsa — «Muallifga yozish» tugmasini bosing.\n\n"
        "💡 Maslahat: rejani katta qilmang. Har kuni 3–5 ta ish — uzoq muddatda eng ko'p natija beradi.")


@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user)
    await m.answer("👋", reply_markup=SHORT_MENU)
    await m.answer(WELCOME.format(name=m.from_user.first_name or "do'stim"), reply_markup=app_kb())


@router.message(Command("bugun"))
async def cmd_today(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user)
    txt, kb = today_view(m.from_user.id)
    await m.answer(txt, reply_markup=kb)


@router.message(Command("hisobot"))
async def cmd_report(m: Message):
    ensure_user(m.from_user)
    await m.answer(report_text(m.from_user.id), reply_markup=app_kb())


@router.message(Command("yordam", "help"))
async def cmd_help(m: Message):
    await m.answer(HELP, reply_markup=help_kb())


@router.message(Command("stats"))
async def stats(m: Message):
    if str(m.from_user.id) != ADMIN_ID:
        return
    n = DB.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    act = DB.execute("SELECT COUNT(DISTINCT h.user_id) FROM habit_log l JOIN habits h ON h.id=l.habit_id "
                     "WHERE l.day>=?", ((now().date() - timedelta(days=7)).isoformat(),)).fetchone()[0]
    await m.answer(f"👥 Foydalanuvchilar: {n}\n🔥 Oxirgi 7 kunda faol: {act}")


class Feedback(StatesGroup):
    msg = State()


@router.callback_query(F.data == "fb")
async def fb_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(Feedback.msg)
    await c.message.answer("✉️ Xabaringizni yozing: taklif, savol yoki topgan xatoingiz.\nRasm yoki ovozli xabar ham bo'ladi.\n\nBekor qilish: /bekor")
    await c.answer()


@router.message(Feedback.msg)
async def fb_send(m: Message, state: FSMContext, bot: Bot):
    await state.clear()
    if m.text and m.text.startswith("/"):
        return await m.answer("Bekor qilindi.")
    if not ADMIN_ID:
        return await m.answer("Hozircha xabar qabul qilinmayapti.")
    u = m.from_user
    head = (f"✉️ <b>Yangi xabar</b>\n👤 {u.full_name}" + (f" (@{u.username})" if u.username else "") +
            f"\n🆔 <code>{u.id}</code>\n\n<i>Javob berish uchun shu xabarga yoki pastdagisiga Reply qiling.</i>")
    try:
        h = await bot.send_message(ADMIN_ID, head)
        cp = await bot.copy_message(ADMIN_ID, m.chat.id, m.message_id)
        DB.execute("INSERT OR REPLACE INTO fb_map VALUES(?,?)", (h.message_id, u.id))
        DB.execute("INSERT OR REPLACE INTO fb_map VALUES(?,?)", (cp.message_id, u.id))
        DB.commit()
        await m.answer("✅ Xabaringiz yuborildi. Rahmat! Tez orada javob beramiz.")
    except Exception as e:
        logging.error("Feedback: %s", e)
        await m.answer("Xabarni yuborib bo'lmadi, keyinroq urinib ko'ring.")


@router.message(F.reply_to_message, F.from_user.id.func(lambda i: str(i) == ADMIN_ID))
async def fb_reply(m: Message, bot: Bot):
    row = DB.execute("SELECT user_id FROM fb_map WHERE admin_msg=?", (m.reply_to_message.message_id,)).fetchone()
    if not row:
        return await m.answer("Bu xabar foydalanuvchi xabariga bog'lanmagan. Kelgan xabarga Reply qiling.")
    try:
        await bot.send_message(row["user_id"], "✉️ <b>Muallifdan javob:</b>")
        await bot.copy_message(row["user_id"], m.chat.id, m.message_id)
        await m.answer("✅ Javob yuborildi.")
    except Exception as e:
        await m.answer(f"Yuborib bo'lmadi: {e}")


class Broadcast(StatesGroup):
    msg = State()


@router.message(Command("xabar"))
async def bc_start(m: Message, state: FSMContext):
    if str(m.from_user.id) != ADMIN_ID:
        return
    n = DB.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    await state.set_state(Broadcast.msg)
    await m.answer(f"📣 Barcha foydalanuvchilarga ({n} kishi) yuboriladigan xabarni yuboring: matn, rasm yoki video.\n"
                   "Bekor qilish: /bekor")


@router.message(Command("bekor"))
async def bc_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("Bekor qilindi.")


@router.message(Broadcast.msg)
async def bc_send(m: Message, state: FSMContext, bot: Bot):
    if str(m.from_user.id) != ADMIN_ID:
        return
    await state.clear()
    ids = [r[0] for r in DB.execute("SELECT id FROM users").fetchall()]
    await m.answer(f"⏳ {len(ids)} kishiga yuborilmoqda...")
    ok = 0
    for uid in ids:
        try:
            await bot.copy_message(uid, m.chat.id, m.message_id)
            ok += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await m.answer(f"✅ Yuborildi: {ok}/{len(ids)}")


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"ID: <code>{m.from_user.id}</code>")


@router.message(F.text.in_(MENU_TEXTS))
async def menu(m: Message, state: FSMContext):
    await state.clear()
    ensure_user(m.from_user)
    uid = m.from_user.id
    if m.text == B_TODAY:
        txt, kb = today_view(uid)
        await m.answer(txt, reply_markup=kb)
    elif m.text == B_ADD:
        await ask_task(m, state)
    elif m.text == B_HABITS:
        txt, kb = habits_view(uid)
        await m.answer(txt, reply_markup=kb)
    elif m.text == B_REPORT:
        await m.answer(report_text(uid))
    elif m.text == B_SETTINGS:
        await show_settings(m, uid)
    elif m.text == B_HELP:
        await m.answer(HELP, reply_markup=help_kb())


async def ask_task(m: Message, state: FSMContext):
    await state.set_state(AddTask.text)
    await m.answer("✍️ Vazifani yozing.\nBir nechta bo'lsa, har birini yangi qatorga yozing:\n\n"
                   "<i>Masalan:\nTOPIK 1 ta test yechish\nAvtomaktabga borish 15:00\nDo'stim bilan uchrashuv 19:30</i>\n\n"
                   "⏰ Vaqt yozsangiz, aynan o'sha soatda eslataman.")


@router.callback_query(F.data == "addtask")
async def cb_addtask(c: CallbackQuery, state: FSMContext):
    await ask_task(c.message, state)
    await c.answer()


@router.message(AddTask.text, F.text)
async def got_task(m: Message, state: FSMContext):
    items = [x.strip(" -•\t") for x in m.text.splitlines() if x.strip(" -•\t")][:20]
    await state.update_data(items=items)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📅 Bugunga", callback_data="tday:0"),
        InlineKeyboardButton(text="📅 Ertaga", callback_data="tday:1")]])
    await m.answer(f"{len(items)} ta vazifa. Qaysi kunga qo'shay?", reply_markup=kb)


@router.callback_query(F.data.startswith("tday:"))
async def cb_tday(c: CallbackQuery, state: FSMContext):
    items = (await state.get_data()).get("items", [])
    await state.clear()
    if not items:
        return await c.answer("Vazifa topilmadi")
    d = (now().date() + timedelta(days=int(c.data[5:]))).isoformat()
    timed = 0
    for it in items:
        title, t = split_time(it)
        timed += bool(t)
        DB.execute("INSERT INTO tasks(user_id, day, title, remind) VALUES(?,?,?,?)", (c.from_user.id, d, title[:100], t))
    DB.commit()
    await c.message.edit_text(f"✅ {len(items)} ta vazifa {'bugungi' if c.data.endswith('0') else 'ertangi'} rejaga qo'shildi." +
                              (f"\n⏰ {timed} tasiga vaqtida eslataman." if timed else ""))
    if c.data.endswith("0"):
        txt, kb = today_view(c.from_user.id)
        await c.message.answer(txt, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data == "today")
async def cb_today(c: CallbackQuery):
    txt, kb = today_view(c.from_user.id)
    try:
        await c.message.edit_text(txt, reply_markup=kb)
    except Exception:
        pass
    await c.answer()


@router.callback_query(F.data == "noop")
async def cb_noop(c: CallbackQuery):
    await c.answer()


@router.callback_query(F.data.startswith("h:"))
async def cb_habit(c: CallbackQuery):
    hid = int(c.data[2:])
    h = DB.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (hid, c.from_user.id)).fetchone()
    if not h:
        return await c.answer()
    d = today()
    if habit_done(hid, d):
        DB.execute("DELETE FROM habit_log WHERE habit_id=? AND day=?", (hid, d))
        msg = "Bekor qilindi"
    else:
        DB.execute("INSERT OR IGNORE INTO habit_log VALUES(?,?)", (hid, d))
        s = streak(hid)
        msg = f"✅ Barakalla! 🔥 {s} kun ketma-ket" if s > 1 else "✅ Barakalla!"
    DB.commit()
    kb_rows = c.message.reply_markup.inline_keyboard if c.message.reply_markup else []
    if any(btn.callback_data == "today" for row in kb_rows for btn in row):
        txt, kb = today_view(c.from_user.id)
        try:
            await c.message.edit_text(txt, reply_markup=kb)
        except Exception:
            pass
    else:  # eslatma xabaridagi tugma
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await c.answer(msg)


@router.callback_query(F.data.startswith("t:"))
async def cb_task(c: CallbackQuery):
    tid = int(c.data[2:])
    kb_rows = c.message.reply_markup.inline_keyboard if c.message.reply_markup else []
    in_plan = any(btn.callback_data == "today" for row in kb_rows for btn in row)
    if in_plan:
        DB.execute("UPDATE tasks SET done=1-done WHERE id=? AND user_id=?", (tid, c.from_user.id))
    else:  # eslatma xabaridagi "Bajardim"
        DB.execute("UPDATE tasks SET done=1 WHERE id=? AND user_id=?", (tid, c.from_user.id))
    DB.commit()
    if in_plan:
        txt, kb = today_view(c.from_user.id)
        try:
            await c.message.edit_text(txt, reply_markup=kb)
        except Exception:
            pass
    else:
        try:
            await c.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    await c.answer("✅ Barakalla!")


@router.callback_query(F.data.startswith("td:"))
async def cb_task_del(c: CallbackQuery):
    DB.execute("DELETE FROM tasks WHERE id=? AND user_id=?", (int(c.data[3:]), c.from_user.id))
    DB.commit()
    txt, kb = today_view(c.from_user.id)
    try:
        await c.message.edit_text(txt, reply_markup=kb)
    except Exception:
        pass
    await c.answer("O'chirildi")


# ---- Odatlar ----
@router.callback_query(F.data == "habits")
async def cb_habits(c: CallbackQuery):
    txt, kb = habits_view(c.from_user.id)
    try:
        await c.message.edit_text(txt, reply_markup=kb)
    except Exception:
        await c.message.answer(txt, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data == "addhabit")
async def cb_addhabit(c: CallbackQuery, state: FSMContext):
    await state.set_state(AddHabit.title)
    await c.message.answer("✍️ Odat nomini yozing.\n<i>Masalan: 🎧 TOPIK tinglash 30 daqiqa</i>")
    await c.answer()


@router.message(AddHabit.title, F.text)
async def got_habit_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:80])
    await state.set_state(AddHabit.remind)
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="🔕 Eslatmasiz", callback_data="hnorem")]])
    await m.answer("⏰ Har kuni soat nechada eslatay? Vaqtni yozing, masalan <b>19:30</b>", reply_markup=kb)


async def save_habit(uid, state: FSMContext, remind):
    data = await state.get_data()
    await state.clear()
    DB.execute("INSERT INTO habits(user_id, title, remind, created) VALUES(?,?,?,?)",
               (uid, data.get("title", "Odat"), remind, today()))
    DB.commit()
    return data.get("title", "Odat")


@router.message(AddHabit.remind, F.text)
async def got_habit_remind(m: Message, state: FSMContext):
    t = valid_time(m.text)
    if not t:
        return await m.answer("Vaqtni shu ko'rinishda yozing: <b>07:30</b>")
    title = await save_habit(m.from_user.id, state, t)
    txt, kb = habits_view(m.from_user.id)
    await m.answer(f"✅ «{title}» qo'shildi. Har kuni {t} da eslataman.")
    await m.answer(txt, reply_markup=kb)


@router.callback_query(AddHabit.remind, F.data == "hnorem")
async def cb_norem(c: CallbackQuery, state: FSMContext):
    title = await save_habit(c.from_user.id, state, None)
    await c.message.edit_text(f"✅ «{title}» qo'shildi (eslatmasiz).")
    txt, kb = habits_view(c.from_user.id)
    await c.message.answer(txt, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data == "tpl")
async def cb_tpl(c: CallbackQuery):
    rows = [[InlineKeyboardButton(text=v[0], callback_data=f"tpl:{k}")] for k, v in TEMPLATES.items()]
    rows.append([InlineKeyboardButton(text="⬅️ Orqaga", callback_data="habits")])
    lines = ["📦 <b>Tayyor shablonlar</b>", ""]
    for v in TEMPLATES.values():
        lines.append(f"<b>{v[0]}</b>")
        lines += [f"  • {t}" + (f" — ⏰ {r}" if r else "") for t, r in v[1]]
    lines.append("\nShablonni qo'shgach, vaqtlarini o'zgartirishingiz mumkin.")
    await c.message.edit_text("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


@router.callback_query(F.data.startswith("tpl:"))
async def cb_tpl_add(c: CallbackQuery):
    name, items = TEMPLATES.get(c.data[4:], (None, []))
    existing = {h["title"] for h in habits(c.from_user.id)}
    n = 0
    for t, r in items:
        if t not in existing:
            DB.execute("INSERT INTO habits(user_id, title, remind, created) VALUES(?,?,?,?)", (c.from_user.id, t, r, today()))
            n += 1
    DB.commit()
    txt, kb = habits_view(c.from_user.id)
    await c.message.edit_text(txt, reply_markup=kb)
    await c.answer(f"✅ {name}: {n} ta odat qo'shildi")


@router.callback_query(F.data.startswith("hm:"))
async def cb_habit_manage(c: CallbackQuery):
    hid = int(c.data[3:])
    h = DB.execute("SELECT * FROM habits WHERE id=? AND user_id=?", (hid, c.from_user.id)).fetchone()
    if not h:
        return await c.answer()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="⏰ Vaqtini o'zgartirish", callback_data=f"hr:{hid}")],
        [InlineKeyboardButton(text="🔕 Eslatmani o'chirish", callback_data=f"hx:{hid}")],
        [InlineKeyboardButton(text="🗑 Odatni o'chirish", callback_data=f"hd:{hid}")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data="habits")],
    ])
    await c.message.edit_text(f"⚙️ <b>{h['title']}</b>\n⏰ {h['remind'] or 'eslatmasiz'} · 🔥 {streak(hid)} kun", reply_markup=kb)
    await c.answer()


@router.callback_query(F.data.startswith("hr:"))
async def cb_habit_time(c: CallbackQuery, state: FSMContext):
    await state.set_state(SetTime.value)
    await state.update_data(target=f"habit:{c.data[3:]}")
    await c.message.answer("⏰ Yangi vaqtni yozing, masalan <b>20:00</b>")
    await c.answer()


@router.callback_query(F.data.startswith("hx:"))
async def cb_habit_norem(c: CallbackQuery):
    DB.execute("UPDATE habits SET remind=NULL WHERE id=? AND user_id=?", (int(c.data[3:]), c.from_user.id))
    DB.commit()
    txt, kb = habits_view(c.from_user.id)
    await c.message.edit_text(txt, reply_markup=kb)
    await c.answer("Eslatma o'chirildi")


@router.callback_query(F.data.startswith("hd:"))
async def cb_habit_del(c: CallbackQuery):
    DB.execute("UPDATE habits SET active=0 WHERE id=? AND user_id=?", (int(c.data[3:]), c.from_user.id))
    DB.commit()
    txt, kb = habits_view(c.from_user.id)
    await c.message.edit_text(txt, reply_markup=kb)
    await c.answer("O'chirildi")


# ---- Sozlamalar ----
async def show_settings(m: Message, uid):
    u = user(uid)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"🌅 Ertalabki reja: {u['morning']}", callback_data="set:morning")],
        [InlineKeyboardButton(text=f"🌙 Kechki xulosa: {u['evening']}", callback_data="set:evening")],
        [InlineKeyboardButton(text=("🔔 Eslatmalar: yoqilgan" if u["notify"] else "🔕 Eslatmalar: o'chirilgan"),
                              callback_data="set:notify")],
        [InlineKeyboardButton(text=("💡 Kun maslahati: yoqilgan" if u["tips"] else "💡 Kun maslahati: o'chirilgan"),
                              callback_data="set:tips")],
    ])
    await m.answer("⚙️ <b>Sozlamalar</b>\n\n🌅 Ertalab — bugungi reja va kun maslahati\n🌙 Kechqurun — kun xulosasi\n"
                   "📊 Yakshanba kechqurun — haftalik hisobot", reply_markup=kb)


@router.callback_query(F.data == "set:tips")
async def cb_tips(c: CallbackQuery):
    DB.execute("UPDATE users SET tips=1-tips WHERE id=?", (c.from_user.id,))
    DB.commit()
    await c.message.delete()
    await show_settings(c.message, c.from_user.id)
    await c.answer()


@router.callback_query(F.data == "set:notify")
async def cb_notify(c: CallbackQuery):
    DB.execute("UPDATE users SET notify=1-notify WHERE id=?", (c.from_user.id,))
    DB.commit()
    await c.message.delete()
    await show_settings(c.message, c.from_user.id)
    await c.answer()


@router.callback_query(F.data.in_({"set:morning", "set:evening"}))
async def cb_settime(c: CallbackQuery, state: FSMContext):
    await state.set_state(SetTime.value)
    await state.update_data(target=c.data[4:])
    await c.message.answer("⏰ Vaqtni yozing, masalan <b>07:30</b>")
    await c.answer()


@router.message(SetTime.value, F.text)
async def got_time(m: Message, state: FSMContext):
    t = valid_time(m.text)
    if not t:
        return await m.answer("Vaqtni shu ko'rinishda yozing: <b>07:30</b>")
    target = (await state.get_data()).get("target", "")
    await state.clear()
    if target.startswith("habit:"):
        DB.execute("UPDATE habits SET remind=? WHERE id=? AND user_id=?", (t, int(target[6:]), m.from_user.id))
        DB.commit()
        txt, kb = habits_view(m.from_user.id)
        await m.answer(f"✅ Eslatma vaqti: {t}")
        await m.answer(txt, reply_markup=kb)
    elif target in ("morning", "evening"):
        DB.execute(f"UPDATE users SET {target}=? WHERE id=?", (t, m.from_user.id))
        DB.commit()
        await m.answer(f"✅ Saqlandi: {t}")
        await show_settings(m, m.from_user.id)


@router.message(F.text)
async def fallback(m: Message):
    ensure_user(m.from_user)
    await m.answer("📱 Rejangizni ilovada boshqaring yoki /bugun deb yozing 👇", reply_markup=app_kb())


# ================= Eslatmalar =================
async def send_safe(bot: Bot, uid, text, kb=None):
    try:
        await bot.send_message(uid, text, reply_markup=kb)
    except Exception as e:
        logging.info("Yuborib bo'lmadi %s: %s", uid, e)


async def tick(bot: Bot, n: datetime):
    hm = n.strftime("%H:%M")
    d = n.date().isoformat()
    for h in DB.execute("SELECT h.* FROM habits h JOIN users u ON u.id=h.user_id "
                        "WHERE h.active=1 AND u.notify=1 AND h.remind=?", (hm,)).fetchall():
        if habit_done(h["id"], d):
            continue
        s = streak(h["id"])
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Bajardim", callback_data=f"h:{h['id']}")]])
        await send_safe(bot, h["user_id"], f"⏰ <b>{h['title']}</b> vaqti keldi!" +
                        (f"\n🔥 {s} kunlik streakni uzmang!" if s else ""), kb)
    for t in DB.execute("SELECT t.* FROM tasks t JOIN users u ON u.id=t.user_id "
                        "WHERE u.notify=1 AND t.done=0 AND t.day=? AND t.remind=?", (d, hm)).fetchall():
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="✅ Bajardim", callback_data=f"t:{t['id']}")]])
        await send_safe(bot, t["user_id"], f"⏰ Eslatma: <b>{t['title']}</b>", kb)
    for u in DB.execute("SELECT * FROM users WHERE notify=1 AND morning=?", (hm,)).fetchall():
        done, total = day_stats(u["id"], d)
        if total:
            txt, kb = today_view(u["id"])
            await send_safe(bot, u["id"], with_tip(u, "🌅 Xayrli tong! Bugungi rejangiz:\n\n" + txt), kb)
        else:
            await send_safe(bot, u["id"], with_tip(u, "🌅 Xayrli tong! Bugun uchun rejangizni ilovada tuzing 📱"), app_kb())
    for u in DB.execute("SELECT * FROM users WHERE notify=1 AND evening=?", (hm,)).fetchall():
        done, total = day_stats(u["id"], d)
        if n.weekday() == 6:
            extra = "" if await is_member(bot, u["id"]) else f"\n\n📢 Kanalimizni kuzatib boring: {CHANNEL}"
            await send_safe(bot, u["id"], "📊 <b>Haftalik hisobot</b>\n\n" + report_text(u["id"]) + extra)
        elif total:
            left = total - done
            msg = (f"🌙 Kun xulosasi: {done}/{total} bajarildi\n{bar(done, total)}\n\n" +
                   ("🎉 Ajoyib kun! Ertaga ham shunday davom eting." if not left else
                    f"Yana {left} ta ish qoldi. Hali ulgursangiz — hozir qiling 💪"))
            txt, kb = today_view(u["id"])
            await send_safe(bot, u["id"], msg, kb if left else None)


async def scheduler(bot: Bot):
    last = None
    while True:
        n = now()
        key = n.strftime("%Y-%m-%d %H:%M")
        if key != last:
            last = key
            try:
                await tick(bot, n)
            except Exception as e:
                logging.exception("tick xato: %s", e)
        await asyncio.sleep(15)


async def main():
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN yo'q (.env)")
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher()
    try:
        import sys
        from api import start_api
        await start_api(bot, token, sys.modules[__name__])
    except Exception as e:
        logging.exception("Mini App API ishga tushmadi: %s", e)
    try:
        await bot.set_my_commands([BotCommand(command="bugun", description="📋 Bugungi reja"),
                                   BotCommand(command="hisobot", description="📊 7 kunlik hisobot"),
                                   BotCommand(command="yordam", description="❓ Yordam")])
    except Exception as e:
        logging.warning("Buyruqlar: %s", e)
    if WEBAPP_URL:
        try:
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="📱 Rejam", web_app=WebAppInfo(url=WEBAPP_URL)))
        except Exception as e:
            logging.warning("Menu tugmasi: %s", e)
    dp.message.outer_middleware(SubGate())
    dp.callback_query.outer_middleware(SubGate())
    dp.include_router(router)
    asyncio.create_task(scheduler(bot))
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
