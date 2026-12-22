"""Apple Kor Telegram boti (aiogram 3) — 1-bosqich.

Imkoniyatlar: til tanlash, ro'yxatdan o'tish (telefon), mijozlar bazasi (SQLite),
katalog, buyurtma, servis, manzil, sotuvchilar, admin panel (/admin):
telefon qo'shish/o'chirish, xabar tarqatish, statistika.
"""
import asyncio
import json
import logging
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, Message, ReplyKeyboardMarkup, ReplyKeyboardRemove, WebAppInfo)

BASE = Path(__file__).parent


# ================= Sozlamalar =================
def load_env():
    env = BASE / ".env"
    if env.exists():
        bare_token = None
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if re.fullmatch(r"\d{6,}:[A-Za-z0-9_-]{20,}", line):
                bare_token = line  # token alohida qatorga yozilgan bo'lsa
            elif "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                if v.strip():
                    os.environ.setdefault(k.strip(), v.strip())
        if bare_token and not os.environ.get("BOT_TOKEN"):
            os.environ["BOT_TOKEN"] = bare_token


def load_data():
    with open(BASE / "data.json", encoding="utf-8") as f:
        return json.load(f)


def save_data():
    tmp = BASE / "data.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(DATA, f, ensure_ascii=False, indent=2)
    tmp.replace(BASE / "data.json")
    export_webapp()


WEBAPP_DIR = BASE / "webapp"


def export_webapp():
    """Mini App uchun webapp/products.json faylini yangilaydi."""
    WEBAPP_DIR.mkdir(exist_ok=True)
    keep = ("id", "category", "name", "memory", "battery", "color", "price", "image", "extra_uz", "extra_ru")
    out = {"categories": DATA["categories"],
           "products": [{k: p.get(k, "") for k in keep} for p in DATA["products"] if p.get("image")]}
    with open(WEBAPP_DIR / "products.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    schedule_github_sync()


# ---------- Mini App'ni GitHub Pages'ga avtomatik yuklash ----------
GH_TOKEN = ""
GH_REPO = ""
_sync_task = None


def schedule_github_sync():
    """products.json va yangi rasmlarni GitHub'ga yuklashni rejalashtiradi (5 soniya kutib, bir marta)."""
    global _sync_task
    if not (GH_TOKEN and GH_REPO):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _sync_task and not _sync_task.done():
        _sync_task.cancel()
    _sync_task = loop.create_task(_github_sync(delay=5))


async def _gh_put(session, path: str, content: bytes, msg: str):
    import base64
    url = f"https://api.github.com/repos/{GH_REPO}/contents/{path}"
    h = {"Authorization": f"Bearer {GH_TOKEN}", "Accept": "application/vnd.github+json"}
    sha = None
    async with session.get(url, headers=h) as r:
        if r.status == 200:
            j = await r.json()
            if base64.b64decode(j.get("content", "")) == content:
                return "same"
            sha = j.get("sha")
    body = {"message": msg, "content": base64.b64encode(content).decode()}
    if sha:
        body["sha"] = sha
    async with session.put(url, headers=h, json=body) as r:
        if r.status not in (200, 201):
            logging.error("GitHub %s: %s %s", path, r.status, (await r.text())[:200])
            return "error"
    return "ok"


async def _github_sync(delay=0):
    import aiohttp
    await asyncio.sleep(delay)
    try:
        async with aiohttp.ClientSession() as session:
            for p in DATA["products"]:
                img = p.get("image")
                if img and not p.get("_uploaded"):
                    f = WEBAPP_DIR / img
                    if f.exists():
                        if await _gh_put(session, img, f.read_bytes(), f"Rasm: {p['name']}") in ("ok", "same"):
                            p["_uploaded"] = True
            res = await _gh_put(session, "products.json", (WEBAPP_DIR / "products.json").read_bytes(), "Katalog yangilandi")
            logging.info("GitHub sync: %s", res)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        logging.error("GitHub sync xato: %s", e)


load_env()
DATA = load_data()
export_webapp()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
GH_TOKEN = os.environ.get("GH_TOKEN", "").strip()
GH_REPO = os.environ.get("GH_REPO", "").strip()
ADMIN_CHAT_ID = os.environ.get("ADMIN_CHAT_ID", "").strip()
# Buyurtmalar boradigan chatlar: vergul bilan bir nechta ID yozish mumkin
ORDER_CHATS = [x.strip() for x in ADMIN_CHAT_ID.split(",") if x.strip()]
ADMIN_IDS = {x.strip() for x in os.environ.get("ADMIN_IDS", "").split(",") if x.strip()}
ADMIN_IDS.update(x for x in ORDER_CHATS if not x.startswith("-"))


def is_admin(uid: int) -> bool:
    return str(uid) in ADMIN_IDS


# ================= Baza =================
DB = sqlite3.connect(BASE / "applekor.db")
DB.row_factory = sqlite3.Row
DB.executescript("""
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, lang TEXT, name TEXT, username TEXT, phone TEXT,
  skipped INTEGER DEFAULT 0, blocked INTEGER DEFAULT 0, created TEXT);
CREATE TABLE IF NOT EXISTS orders(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, product TEXT, phone TEXT, created TEXT);
""")
DB.commit()


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def get_user(uid: int):
    return DB.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def upsert_user(u, **fields):
    if not get_user(u.id):
        DB.execute("INSERT INTO users(id, name, username, created) VALUES(?,?,?,?)",
                   (u.id, u.full_name, u.username, now()))
    else:
        DB.execute("UPDATE users SET name=?, username=?, blocked=0 WHERE id=?", (u.full_name, u.username, u.id))
    for k, v in fields.items():
        DB.execute(f"UPDATE users SET {k}=? WHERE id=?", (v, u.id))
    DB.commit()


def lang_of(uid: int) -> str:
    r = get_user(uid)
    return (r["lang"] if r and r["lang"] else "uz")


# ================= Matnlar =================
T = {
    "uz": {
        "welcome": "Assalomu alaykum! 👋\n<b>Apple Kor</b> botiga xush kelibsiz.\n\n🇰🇷 Telefonlar Koreadan to'g'ridan-to'g'ri, birinchi qo'ldan.\n✅ 100% tekshirilgan · UZIMEI · Sug'urta 3 oy\n\nKerakli bo'limni tanlang 👇",
        "register": "📝 Ro'yxatdan o'tish\n\nYangi telefonlar, chegirmalar va buyurtma holati haqida xabar olish uchun telefon raqamingizni yuboring 👇",
        "registered": "✅ Ro'yxatdan o'tdingiz! Rahmat.",
        "skip": "⏭ Keyinroq",
        "menu": "Asosiy menyu 👇",
        "btn_products": "📱 Mahsulotlar",
        "btn_service": "🛠 Servis xizmatlari",
        "btn_address": "📍 Manzil",
        "btn_sellers": "👤 Sotuvchilar",
        "btn_lang": "🌐 Tilni o'zgartirish",
        "btn_catalog": "🛍 Katalog (rasmlar bilan)",
        "btn_faq": "❓ Savol-javob",
        "faq_title": "❓ <b>Ko'p beriladigan savollar</b>\nSavolni tanlang 👇",
        "choose_cat": "Kategoriyani tanlang:",
        "choose_model": "Modelni tanlang:",
        "empty": "Hozircha bu bo'limda telefon yo'q. Tez orada qo'shiladi 🙌",
        "memory": "Xotira", "battery": "Batareya", "color": "Rang", "price": "Narx",
        "order": "🛒 Buyurtma berish",
        "back": "⬅️ Orqaga",
        "ask_phone": "Buyurtma uchun telefon raqamingizni yuboring.\nPastdagi tugmani bosing yoki raqamni yozing 👇",
        "share_phone": "📞 Raqamni yuborish",
        "cancel": "❌ Bekor qilish",
        "cancelled": "Bekor qilindi.",
        "ordered": "✅ Rahmat! Buyurtmangiz qabul qilindi.\nSotuvchimiz tez orada siz bilan bog'lanadi.",
        "service_title": "🛠 <b>Servis xizmatlari</b>\n",
        "service_ask": "Xizmatdan foydalanish uchun sotuvchiga yozing yoki qo'ng'iroq qiling 👇",
        "address_title": "📍 <b>Manzil</b>",
        "hours": "🕘 Ish vaqti",
        "phones": "📞 Telefon",
        "sellers_title": "👤 <b>Sotuvchilar</b>\nBemalol yozing yoki qo'ng'iroq qiling:",
        "write": "✍️ Yozish",
        "bad_phone": "Raqamni to'g'ri yozing, masalan: +998 90 123 45 67",
    },
    "ru": {
        "welcome": "Здравствуйте! 👋\nДобро пожаловать в бот <b>Apple Kor</b>.\n\n🇰🇷 Телефоны напрямую из Кореи, первые руки.\n✅ 100% проверены · UZIMEI · Страховка 3 месяца\n\nВыберите раздел 👇",
        "register": "📝 Регистрация\n\nОтправьте номер телефона, чтобы получать новости о новых телефонах, скидках и статусе заказа 👇",
        "registered": "✅ Вы зарегистрированы! Спасибо.",
        "skip": "⏭ Позже",
        "menu": "Главное меню 👇",
        "btn_products": "📱 Товары",
        "btn_service": "🛠 Сервисные услуги",
        "btn_address": "📍 Адрес",
        "btn_sellers": "👤 Продавцы",
        "btn_lang": "🌐 Сменить язык",
        "btn_catalog": "🛍 Каталог (с фото)",
        "btn_faq": "❓ Вопросы-ответы",
        "faq_title": "❓ <b>Частые вопросы</b>\nВыберите вопрос 👇",
        "choose_cat": "Выберите категорию:",
        "choose_model": "Выберите модель:",
        "empty": "В этом разделе пока нет телефонов. Скоро добавим 🙌",
        "memory": "Память", "battery": "Батарея", "color": "Цвет", "price": "Цена",
        "order": "🛒 Заказать",
        "back": "⬅️ Назад",
        "ask_phone": "Отправьте номер телефона для заказа.\nНажмите кнопку ниже или напишите номер 👇",
        "share_phone": "📞 Отправить номер",
        "cancel": "❌ Отмена",
        "cancelled": "Отменено.",
        "ordered": "✅ Спасибо! Заказ принят.\nПродавец скоро свяжется с вами.",
        "service_title": "🛠 <b>Сервисные услуги</b>\n",
        "service_ask": "Чтобы воспользоваться услугой, напишите или позвоните продавцу 👇",
        "address_title": "📍 <b>Адрес</b>",
        "hours": "🕘 Время работы",
        "phones": "📞 Телефон",
        "sellers_title": "👤 <b>Продавцы</b>\nПишите или звоните:",
        "write": "✍️ Написать",
        "bad_phone": "Введите номер правильно, например: +998 90 123 45 67",
    },
}
CHOOSE_LANG = "Tilni tanlang / Выберите язык"


def t(uid: int, key: str) -> str:
    return T[lang_of(uid)][key]


def all_texts(key: str):
    return {T["uz"][key], T["ru"][key]}


# ================= Klaviaturalar =================
def lang_kb():
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data="lang:uz"),
        InlineKeyboardButton(text="🇷🇺 Русский", callback_data="lang:ru"),
    ]])


def main_kb(uid: int):
    top = []
    if WEBAPP_URL:
        top = [[KeyboardButton(text=t(uid, "btn_catalog"),
                               web_app=WebAppInfo(url=f"{WEBAPP_URL}?lang={lang_of(uid)}"))]]
    return ReplyKeyboardMarkup(resize_keyboard=True, keyboard=top + [
        [KeyboardButton(text=t(uid, "btn_products")), KeyboardButton(text=t(uid, "btn_service"))],
        [KeyboardButton(text=t(uid, "btn_address")), KeyboardButton(text=t(uid, "btn_sellers"))],
        [KeyboardButton(text=t(uid, "btn_faq")), KeyboardButton(text=t(uid, "btn_lang"))],
    ])


def phone_kb(uid: int, cancel_key="cancel"):
    return ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True, keyboard=[
        [KeyboardButton(text=t(uid, "share_phone"), request_contact=True)],
        [KeyboardButton(text=t(uid, cancel_key))],
    ])


def cats_kb(uid: int):
    L = lang_of(uid)
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=c[L], callback_data=f"cat:{c['id']}")] for c in DATA["categories"]])


def models_kb(uid: int, cat: str):
    rows = [[InlineKeyboardButton(text=f"{p['name']} · {p['memory']}", callback_data=f"prod:{p['id']}")]
            for p in DATA["products"] if p["category"] == cat]
    rows.append([InlineKeyboardButton(text=t(uid, "back"), callback_data="cats")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def product_kb(uid: int, p):
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t(uid, "order"), callback_data=f"order:{p['id']}")],
        [InlineKeyboardButton(text=t(uid, "back"), callback_data=f"cat:{p['category']}")],
    ])


def sellers_inline(uid: int):
    rows = [[InlineKeyboardButton(text=f"{t(uid, 'write')}: {x['name']}",
                                  url=f"https://t.me/{x['username'].lstrip('@')}")]
            for x in DATA["sellers"] if x.get("username")]
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def find_product(pid: str):
    return next((p for p in DATA["products"] if p["id"] == pid), None)


def product_text(uid: int, p) -> str:
    L = lang_of(uid)
    lines = [f"<b>{p['name']}</b>"]
    if p.get("memory"):
        lines.append(f"💾 {t(uid, 'memory')}: {p['memory']}")
    if p.get("battery"):
        lines.append(f"🔋 {t(uid, 'battery')}: {p['battery']}")
    if p.get("color"):
        lines.append(f"🎨 {t(uid, 'color')}: {p['color']}")
    if p.get(f"extra_{L}"):
        lines.append(f"✅ {p[f'extra_{L}']}")
    if p.get("price"):
        lines.append(f"\n💰 {t(uid, 'price')}: <b>{p['price']}</b>")
    return "\n".join(lines)


def parse_phone(m: Message):
    if m.contact:
        return m.contact.phone_number
    digits = "".join(ch for ch in (m.text or "") if ch.isdigit())
    return m.text.strip() if len(digits) >= 9 else None


router = Router()


class Reg(StatesGroup):
    phone = State()


class Order(StatesGroup):
    phone = State()


# ================= Boshlash va ro'yxatdan o'tish =================
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    r = get_user(m.from_user.id)
    upsert_user(m.from_user)
    if r and r["lang"]:
        await m.answer(t(m.from_user.id, "welcome"), reply_markup=main_kb(m.from_user.id))
    else:
        await m.answer(CHOOSE_LANG, reply_markup=lang_kb())


@router.callback_query(F.data.startswith("lang:"))
async def set_lang(c: CallbackQuery, state: FSMContext):
    uid = c.from_user.id
    upsert_user(c.from_user, lang=c.data.split(":")[1])
    await c.message.delete()
    r = get_user(uid)
    if not r["phone"] and not r["skipped"]:
        await state.set_state(Reg.phone)
        await c.message.answer(t(uid, "register"), reply_markup=phone_kb(uid, "skip"))
    else:
        await c.message.answer(t(uid, "welcome"), reply_markup=main_kb(uid))
    await c.answer()


@router.message(Reg.phone, F.text.in_(all_texts("skip")))
async def reg_skip(m: Message, state: FSMContext):
    await state.clear()
    upsert_user(m.from_user, skipped=1)
    await m.answer(t(m.from_user.id, "welcome"), reply_markup=main_kb(m.from_user.id))


@router.message(Reg.phone)
async def reg_phone(m: Message, state: FSMContext):
    uid = m.from_user.id
    phone = parse_phone(m)
    if not phone:
        await m.answer(t(uid, "bad_phone"))
        return
    await state.clear()
    upsert_user(m.from_user, phone=phone)
    await m.answer(t(uid, "registered"))
    await m.answer(t(uid, "welcome"), reply_markup=main_kb(uid))


@router.message(F.text.in_(all_texts("btn_lang")))
async def change_lang(m: Message):
    await m.answer(CHOOSE_LANG, reply_markup=lang_kb())


# ================= Katalog =================
@router.message(F.text.in_(all_texts("btn_products")))
async def products(m: Message):
    await m.answer(t(m.from_user.id, "choose_cat"), reply_markup=cats_kb(m.from_user.id))


async def safe_edit(c: CallbackQuery, text: str, kb):
    if c.message.photo:
        await c.message.delete()
        await c.message.answer(text, reply_markup=kb)
    else:
        await c.message.edit_text(text, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data == "cats")
async def back_to_cats(c: CallbackQuery):
    await safe_edit(c, t(c.from_user.id, "choose_cat"), cats_kb(c.from_user.id))


@router.callback_query(F.data.startswith("cat:"))
async def show_cat(c: CallbackQuery):
    uid, cat = c.from_user.id, c.data.split(":")[1]
    if not any(p["category"] == cat for p in DATA["products"]):
        await c.answer(t(uid, "empty"), show_alert=True)
        return
    await safe_edit(c, t(uid, "choose_model"), models_kb(uid, cat))


@router.callback_query(F.data.startswith("prod:"))
async def show_prod(c: CallbackQuery):
    uid = c.from_user.id
    p = find_product(c.data.split(":")[1])
    if not p:
        await c.answer("—")
        return
    pic = p.get("photo") or (FSInputFile(BASE / "webapp" / p["image"]) if p.get("image") and (BASE / "webapp" / p["image"]).exists() else None)
    if pic:
        await c.message.delete()
        msg = await c.message.answer_photo(pic, caption=product_text(uid, p), reply_markup=product_kb(uid, p))
        if not p.get("photo") and msg.photo:
            p["photo"] = msg.photo[-1].file_id  # keyingi safar tezroq yuborish uchun
            save_data()
        await c.answer()
    else:
        await safe_edit(c, product_text(uid, p), product_kb(uid, p))


# ================= Buyurtma =================
async def send_order(bot: Bot, m_user, pid: str, phone: str):
    p = find_product(pid)
    item = (f"{p['name']} {p['memory']} {p.get('color', '')}".strip() + (f" — {p['price']}" if p.get("price") else "")) if p else pid
    DB.execute("INSERT INTO orders(user_id, product, phone, created) VALUES(?,?,?,?)", (m_user.id, item, phone, now()))
    DB.commit()
    if not ADMIN_CHAT_ID:
        logging.warning("ADMIN_CHAT_ID yo'q — buyurtma faqat bazaga yozildi")
        return
    who = f"@{m_user.username}" if m_user.username else m_user.full_name
    txt = (f"🛒 <b>Yangi buyurtma</b>\n\n📱 {item}\n👤 {who}\n📞 {phone}\n"
           f"🌐 Til: {lang_of(m_user.id)}\n🆔 <a href=\"tg://user?id={m_user.id}\">{m_user.id}</a>")
    for chat in ORDER_CHATS:
        try:
            await bot.send_message(chat, txt)
        except Exception as e:
            logging.error("Adminga (%s) yuborib bo'lmadi: %s", chat, e)


@router.callback_query(F.data.startswith("order:"))
async def order_start(c: CallbackQuery, state: FSMContext, bot: Bot):
    uid, pid = c.from_user.id, c.data.split(":")[1]
    r = get_user(uid)
    if r and r["phone"]:
        await send_order(bot, c.from_user, pid, r["phone"])
        await c.message.answer(t(uid, "ordered"), reply_markup=main_kb(uid))
    else:
        await state.set_state(Order.phone)
        await state.update_data(pid=pid)
        await c.message.answer(t(uid, "ask_phone"), reply_markup=phone_kb(uid))
    await c.answer()


@router.message(Order.phone, F.text.in_(all_texts("cancel")))
async def order_cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer(t(m.from_user.id, "cancelled"), reply_markup=main_kb(m.from_user.id))


@router.message(Order.phone)
async def order_phone(m: Message, state: FSMContext, bot: Bot):
    uid = m.from_user.id
    phone = parse_phone(m)
    if not phone:
        await m.answer(t(uid, "bad_phone"))
        return
    data = await state.get_data()
    await state.clear()
    upsert_user(m.from_user, phone=phone)
    await send_order(bot, m.from_user, data.get("pid", ""), phone)
    await m.answer(t(uid, "ordered"), reply_markup=main_kb(uid))


@router.message(F.web_app_data)
async def webapp_order(m: Message, state: FSMContext, bot: Bot):
    uid = m.from_user.id
    try:
        d = json.loads(m.web_app_data.data)
    except Exception:
        return
    if d.get("action") != "order" or not find_product(d.get("pid", "")):
        return
    r = get_user(uid)
    if r and r["phone"]:
        await send_order(bot, m.from_user, d["pid"], r["phone"])
        await m.answer(t(uid, "ordered"), reply_markup=main_kb(uid))
    else:
        await state.set_state(Order.phone)
        await state.update_data(pid=d["pid"])
        await m.answer(t(uid, "ask_phone"), reply_markup=phone_kb(uid))


# ================= Servis, manzil, sotuvchilar =================
@router.message(F.text.in_(all_texts("btn_service")))
async def service(m: Message):
    uid, L = m.from_user.id, lang_of(m.from_user.id)
    lines = [t(uid, "service_title")]
    for s in DATA["services"]:
        price = f" — {s['price']}" if s.get("price") and "___" not in s["price"] else ""
        lines.append(f"• {s[L]}{price}")
    lines.append("\n" + t(uid, "service_ask"))
    await m.answer("\n".join(lines), reply_markup=sellers_inline(uid))


@router.message(F.text.in_(all_texts("btn_address")))
async def address(m: Message):
    uid, L, s = m.from_user.id, lang_of(m.from_user.id), DATA["shop"]
    txt = (f"{t(uid, 'address_title')}\n{s[f'address_{L}']}\n\n" +
           (f"{t(uid, 'hours')}: {s[f'hours_{L}']}\n" if s.get(f"hours_{L}") and "__" not in s[f"hours_{L}"] else "") +
           f"{t(uid, 'phones')}: " + ", ".join(s["phones"]) +
           f"\n\n📢 {s['channel']}\n📸 {s['instagram']}")
    await m.answer(txt, disable_web_page_preview=True)
    if s.get("latitude") and s.get("longitude"):
        await m.answer_location(s["latitude"], s["longitude"])


@router.message(F.text.in_(all_texts("btn_sellers")))
async def sellers(m: Message):
    uid, L = m.from_user.id, lang_of(m.from_user.id)
    lines = [t(uid, "sellers_title"), ""]
    for x in DATA["sellers"]:
        line = f"• <b>{x['name']}</b> — {x[f'role_{L}']}"
        if x.get("username"):
            line += f"\n   {x['username']}"
        if x.get("phone"):
            line += f"\n   📞 {x['phone']}"
        lines.append(line)
    await m.answer("\n".join(lines), reply_markup=sellers_inline(uid))


# ================= Savol-javob =================
def faq_kb(uid: int):
    L = lang_of(uid)
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=q[f"q_{L}"], callback_data=f"faq:{i}")] for i, q in enumerate(DATA.get("faq", []))])


@router.message(F.text.in_(all_texts("btn_faq")))
async def faq(m: Message):
    await m.answer(t(m.from_user.id, "faq_title"), reply_markup=faq_kb(m.from_user.id))


@router.callback_query(F.data == "faqs")
async def faq_back(c: CallbackQuery):
    await c.message.edit_text(t(c.from_user.id, "faq_title"), reply_markup=faq_kb(c.from_user.id))
    await c.answer()


@router.callback_query(F.data.startswith("faq:"))
async def faq_item(c: CallbackQuery):
    uid, L = c.from_user.id, lang_of(c.from_user.id)
    items = DATA.get("faq", [])
    i = int(c.data.split(":")[1])
    if i >= len(items):
        return await c.answer()
    q = items[i]
    kb = sellers_inline(uid)
    rows = (list(kb.inline_keyboard) if kb else []) + [[InlineKeyboardButton(text=t(uid, "back"), callback_data="faqs")]]
    await c.message.edit_text(f"<b>{q[f'q_{L}']}</b>\n\n{q[f'a_{L}']}", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


# ================= ADMIN PANEL =================
class Add(StatesGroup):
    category = State()
    photo = State()
    name = State()
    memory = State()
    battery = State()
    color = State()
    price = State()
    confirm = State()


class EditPrice(StatesGroup):
    value = State()


class Broadcast(StatesGroup):
    message = State()
    confirm = State()


def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="➕ Telefon qo'shish", callback_data="adm:add")],
        [InlineKeyboardButton(text="💲 Narxni o'zgartirish", callback_data="adm:price")],
        [InlineKeyboardButton(text="📋 Telefonlar / o'chirish", callback_data="adm:list")],
        [InlineKeyboardButton(text="📣 Xabar tarqatish", callback_data="adm:bc")],
        [InlineKeyboardButton(text="📊 Statistika", callback_data="adm:stats")],
    ])


STOP_KB = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[[KeyboardButton(text="⛔ To'xtatish")]])
SKIP_STOP_KB = ReplyKeyboardMarkup(resize_keyboard=True, keyboard=[
    [KeyboardButton(text="➡️ O'tkazib yuborish")], [KeyboardButton(text="⛔ To'xtatish")]])
SKIP = "➡️ O'tkazib yuborish"


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Chat ID: <code>{m.chat.id}</code>")


@router.message(Command("admin"))
async def admin_panel(m: Message, state: FSMContext):
    if not is_admin(m.from_user.id):
        return
    await state.clear()
    await m.answer("🔐 <b>Admin panel</b>", reply_markup=admin_kb())


@router.message(F.text == "⛔ To'xtatish")
async def admin_stop(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("To'xtatildi.", reply_markup=main_kb(m.from_user.id))
    if is_admin(m.from_user.id):
        await m.answer("🔐 <b>Admin panel</b>", reply_markup=admin_kb())


@router.callback_query(F.data == "adm:stats")
async def adm_stats(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    def q(sql, *a):
        return DB.execute(sql, a).fetchone()[0]
    today = datetime.now().strftime("%Y-%m-%d") + "%"
    txt = ("📊 <b>Statistika</b>\n\n"
           f"👥 Foydalanuvchilar: {q('SELECT COUNT(*) FROM users')}\n"
           f"📞 Raqam qoldirganlar: {q('SELECT COUNT(*) FROM users WHERE phone IS NOT NULL')}\n"
           f"🆕 Bugun qo'shilgan: {q('SELECT COUNT(*) FROM users WHERE created LIKE ?', today)}\n"
           f"🚫 Botni bloklaganlar: {q('SELECT COUNT(*) FROM users WHERE blocked=1')}\n\n"
           f"🛒 Buyurtmalar jami: {q('SELECT COUNT(*) FROM orders')}\n"
           f"🛒 Bugungi buyurtmalar: {q('SELECT COUNT(*) FROM orders WHERE created LIKE ?', today)}\n"
           f"📱 Katalogda telefonlar: {len(DATA['products'])}")
    await c.message.answer(txt)
    await c.answer()


# ---- Telefon qo'shish ----
@router.callback_query(F.data == "adm:add")
async def add_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer()
    await state.set_state(Add.category)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=x["uz"], callback_data=f"addcat:{x['id']}")] for x in DATA["categories"]])
    await c.message.answer("1/7 · Kategoriyani tanlang:", reply_markup=kb)
    await c.answer()


@router.callback_query(Add.category, F.data.startswith("addcat:"))
async def add_cat(c: CallbackQuery, state: FSMContext):
    await state.update_data(category=c.data.split(":")[1])
    await state.set_state(Add.photo)
    await c.message.answer("2/7 · Telefonning rasmini yuboring (bitta rasm):", reply_markup=SKIP_STOP_KB)
    await c.answer()


@router.message(Add.photo)
async def add_photo(m: Message, state: FSMContext):
    if m.photo:
        await state.update_data(photo=m.photo[-1].file_id)
    elif m.text == SKIP:
        await state.update_data(photo="")
    else:
        return await m.answer("Rasm yuboring yoki «O'tkazib yuborish» ni bosing.")
    await state.set_state(Add.name)
    await m.answer("3/7 · Model nomi (masalan: iPhone 14 Pro):", reply_markup=STOP_KB)


@router.message(Add.name, F.text)
async def add_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip())
    await state.set_state(Add.memory)
    await m.answer("4/7 · Xotira (masalan: 256GB yoki 8/256GB):", reply_markup=STOP_KB)


@router.message(Add.memory, F.text)
async def add_memory(m: Message, state: FSMContext):
    await state.update_data(memory=m.text.strip())
    await state.set_state(Add.battery)
    await m.answer("5/7 · Batareya foizi (masalan: 85%):", reply_markup=SKIP_STOP_KB)


@router.message(Add.battery, F.text)
async def add_battery(m: Message, state: FSMContext):
    v = "" if m.text == SKIP else m.text.strip()
    if v and not v.endswith("%") and v.isdigit():
        v += "%"
    await state.update_data(battery=v)
    await state.set_state(Add.color)
    await m.answer("6/7 · Rangi (masalan: Deep Purple):", reply_markup=SKIP_STOP_KB)


@router.message(Add.color, F.text)
async def add_color(m: Message, state: FSMContext):
    await state.update_data(color="" if m.text == SKIP else m.text.strip())
    await state.set_state(Add.price)
    await m.answer("7/7 · Narxi (masalan: 650 $):", reply_markup=STOP_KB)


@router.message(Add.price, F.text)
async def add_price(m: Message, state: FSMContext):
    await state.update_data(price=m.text.strip())
    d = await state.get_data()
    await state.set_state(Add.confirm)
    preview = {"name": d["name"], "memory": d["memory"], "battery": d["battery"], "color": d["color"],
               "price": d["price"], "extra_uz": "UZIMEI ✓ · Sug'urta 3 oy"}
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Saqlash", callback_data="addsave"),
        InlineKeyboardButton(text="❌ Bekor", callback_data="addcancel")]])
    await m.answer("Ko'rinishi:", reply_markup=ReplyKeyboardRemove())
    text = product_text(m.from_user.id, preview)
    if d.get("photo"):
        await m.answer_photo(d["photo"], caption=text, reply_markup=kb)
    else:
        await m.answer(text, reply_markup=kb)


@router.callback_query(Add.confirm, F.data == "addsave")
async def add_save(c: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    base = re.sub(r"[^a-z0-9]", "", (d["name"] + d["memory"]).lower())[:24] or "tel"
    pid, i = base, 2
    while find_product(pid):
        pid, i = f"{base}{i}", i + 1
    image = ""
    if d.get("photo"):
        try:
            (WEBAPP_DIR / "img").mkdir(parents=True, exist_ok=True)
            await bot.download(d["photo"], destination=WEBAPP_DIR / "img" / f"{pid}.jpg")
            image = f"img/{pid}.jpg"
        except Exception as e:
            logging.error("Rasmni yuklab bo'lmadi: %s", e)
    DATA["products"].append({
        "id": pid, "category": d["category"], "name": d["name"], "memory": d["memory"],
        "battery": d["battery"], "color": d["color"], "price": d["price"], "photo": d.get("photo", ""),
        "image": image,
        "extra_uz": "UZIMEI ✓ · Sug'urta 3 oy", "extra_ru": "UZIMEI ✓ · Страховка 3 месяца"})
    save_data()
    note = "\n🌐 Mini App 1-2 daqiqada yangilanadi." if (GH_TOKEN and GH_REPO) else ""
    await c.message.answer(f"✅ Saqlandi: {d['name']} {d['memory']}{note}", reply_markup=main_kb(c.from_user.id))
    await c.message.answer("🔐 <b>Admin panel</b>", reply_markup=admin_kb())
    await c.answer()


@router.callback_query(Add.confirm, F.data == "addcancel")
async def add_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.answer("Bekor qilindi.", reply_markup=main_kb(c.from_user.id))
    await c.answer()


# ---- Ro'yxat va o'chirish ----
def list_kb():
    rows = [[InlineKeyboardButton(text=f"❌ {p['name']} {p['memory']} · {p.get('price', '')}",
                                  callback_data=f"del:{p['id']}")] for p in DATA["products"]]
    return InlineKeyboardMarkup(inline_keyboard=rows or [[InlineKeyboardButton(text="(bo'sh)", callback_data="noop")]])


@router.callback_query(F.data == "adm:list")
async def adm_list(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    await c.message.answer(f"📋 Katalogda {len(DATA['products'])} ta telefon.\nO'chirish uchun bosing (sotilganlarni):",
                           reply_markup=list_kb())
    await c.answer()


@router.callback_query(F.data.startswith("del:"))
async def adm_del_ask(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    p = find_product(c.data.split(":", 1)[1])
    if not p:
        return await c.answer("Topilmadi", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🗑 Ha, o'chirish", callback_data=f"delok:{p['id']}"),
        InlineKeyboardButton(text="Yo'q", callback_data="adm:list")]])
    await c.message.edit_text(f"«{p['name']} {p['memory']}» o'chirilsinmi?", reply_markup=kb)
    await c.answer()


@router.callback_query(F.data.startswith("delok:"))
async def adm_del(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    pid = c.data.split(":", 1)[1]
    DATA["products"] = [p for p in DATA["products"] if p["id"] != pid]
    save_data()
    await c.message.edit_text("✅ O'chirildi.", reply_markup=list_kb())
    await c.answer()


# ---- Narxni o'zgartirish ----
@router.callback_query(F.data == "adm:price")
async def price_list(c: CallbackQuery):
    if not is_admin(c.from_user.id):
        return await c.answer()
    rows = [[InlineKeyboardButton(text=f"{p['name']} {p['memory']} {p.get('color', '')[:14]} · {p.get('price') or '—'}",
                                  callback_data=f"pr:{p['id']}")] for p in DATA["products"]]
    await c.message.answer("💲 Qaysi telefonning narxini o'zgartiramiz?", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))
    await c.answer()


@router.callback_query(F.data.startswith("pr:"))
async def price_ask(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer()
    p = find_product(c.data.split(":", 1)[1])
    if not p:
        return await c.answer("Topilmadi", show_alert=True)
    await state.set_state(EditPrice.value)
    await state.update_data(pid=p["id"])
    await c.message.answer(f"«{p['name']} {p['memory']}» uchun yangi narxni yozing (masalan: 650 $):", reply_markup=STOP_KB)
    await c.answer()


@router.message(EditPrice.value, F.text)
async def price_set(m: Message, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    p = find_product(d.get("pid", ""))
    if p:
        p["price"] = m.text.strip()
        save_data()
        await m.answer(f"✅ {p['name']} {p['memory']}: {p['price']}", reply_markup=main_kb(m.from_user.id))
    await m.answer("🔐 <b>Admin panel</b>", reply_markup=admin_kb())


# ---- Xabar tarqatish ----
@router.callback_query(F.data == "adm:bc")
async def bc_start(c: CallbackQuery, state: FSMContext):
    if not is_admin(c.from_user.id):
        return await c.answer()
    await state.set_state(Broadcast.message)
    await c.message.answer("📣 Hammaga yuboriladigan xabarni yuboring (matn, rasm yoki video):", reply_markup=STOP_KB)
    await c.answer()


@router.message(Broadcast.message)
async def bc_preview(m: Message, state: FSMContext):
    await state.update_data(chat_id=m.chat.id, msg_id=m.message_id)
    await state.set_state(Broadcast.confirm)
    n = DB.execute("SELECT COUNT(*) FROM users WHERE blocked=0").fetchone()[0]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text=f"✅ {n} kishiga yuborish", callback_data="bcok"),
        InlineKeyboardButton(text="❌ Bekor", callback_data="bccancel")]])
    await m.answer("Yuqoridagi xabar yuborilsinmi?", reply_markup=kb)


@router.callback_query(Broadcast.confirm, F.data == "bccancel")
async def bc_cancel(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await c.message.edit_text("Bekor qilindi.")
    await c.answer()


@router.callback_query(Broadcast.confirm, F.data == "bcok")
async def bc_send(c: CallbackQuery, state: FSMContext, bot: Bot):
    d = await state.get_data()
    await state.clear()
    await c.message.edit_text("⏳ Yuborilmoqda...")
    await c.answer()
    ids = [r[0] for r in DB.execute("SELECT id FROM users WHERE blocked=0").fetchall()]
    ok = fail = 0
    for uid in ids:
        try:
            await bot.copy_message(uid, d["chat_id"], d["msg_id"])
            ok += 1
        except TelegramRetryAfter as e:
            await asyncio.sleep(e.retry_after)
            try:
                await bot.copy_message(uid, d["chat_id"], d["msg_id"])
                ok += 1
            except Exception:
                fail += 1
        except TelegramForbiddenError:
            DB.execute("UPDATE users SET blocked=1 WHERE id=?", (uid,))
            fail += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    DB.commit()
    await c.message.answer(f"📣 Tayyor!\n✅ Yetkazildi: {ok}\n❌ Yetmadi: {fail}",
                           reply_markup=main_kb(c.from_user.id))


@router.message(Command("reload"))
async def reload_data(m: Message):
    global DATA
    if not is_admin(m.from_user.id):
        return
    DATA = load_data()
    await m.answer(f"✅ data.json qayta yuklandi: {len(DATA['products'])} ta telefon")


@router.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()


@router.message()
async def fallback(m: Message):
    if not get_user(m.from_user.id) or not lang_of(m.from_user.id):
        upsert_user(m.from_user)
    await m.answer(t(m.from_user.id, "menu"), reply_markup=main_kb(m.from_user.id))


async def main():
    logging.basicConfig(level=logging.INFO)
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise SystemExit("BOT_TOKEN topilmadi: .env faylga BOT_TOKEN=... yozing")
    from aiogram.client.default import DefaultBotProperties
    bot = Bot(token, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    await bot.delete_webhook(drop_pending_updates=True)
    schedule_github_sync()
    if not ADMIN_IDS:
        logging.warning("ADMIN_CHAT_ID yozilmagan: botga /id deb yozing va raqamni .env ga qo'ying")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
