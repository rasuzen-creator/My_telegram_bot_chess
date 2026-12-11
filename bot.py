import asyncio
import html
import logging
import os
from urllib.parse import quote

import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from aiogram.utils.keyboard import ReplyKeyboardBuilder
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

logging.basicConfig(level=logging.INFO)

# ---------- Sozlamalar (Render > Environment) ----------
TOKEN = os.environ["BOT_TOKEN"]
SITE_URL = os.getenv("SITE_URL", "https://lichess.org")
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()}
BASE_URL = os.getenv("RENDER_EXTERNAL_URL")  # Render o'zi beradi
SECRET = os.getenv("WEBHOOK_SECRET", "chess-secret-token")
PORT = int(os.getenv("PORT", "10000"))
# Supabase Session pooler (parol URL ichida emas, alohida beriladi)
DB_HOST = os.environ["DB_HOST"]
DB_USER = os.environ["DB_USER"]
DB_PASSWORD = os.environ["DB_PASSWORD"]
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "postgres")
REF_POINTS = 10

# ---------- Ma'lumotlar bazasi (Supabase Postgres) ----------
pool: asyncpg.Pool = None


async def init_db():
    global pool
    pool = await asyncpg.create_pool(
        host=DB_HOST, port=DB_PORT, user=DB_USER,
        password=DB_PASSWORD, database=DB_NAME,
        min_size=1, max_size=3, ssl="require", statement_cache_size=0,
    )
    await pool.execute(
        "CREATE TABLE IF NOT EXISTS chess_users("
        "id BIGINT PRIMARY KEY, name TEXT, lang TEXT DEFAULT 'uz', "
        "points INT DEFAULT 0, invited_by BIGINT)"
    )
    await pool.execute(
        "CREATE TABLE IF NOT EXISTS chess_tournaments(id SERIAL PRIMARY KEY, text TEXT)"
    )
    # Supabase API orqali tashqaridan kirishni yopamiz (bot to'g'ridan-to'g'ri ulanadi)
    await pool.execute("ALTER TABLE chess_users ENABLE ROW LEVEL SECURITY")
    await pool.execute("ALTER TABLE chess_tournaments ENABLE ROW LEVEL SECURITY")


# ---------- Matnlar ----------
T = {
    "uz": dict(
        b_play="♟ O'ynash", b_invite="🤝 Do'stni chaqirish", b_rating="🏆 Reyting",
        b_tour="📅 Turnirlar", b_ref="🎁 Takliflarim", b_lang="🌐 Til",
        b_admin="🛠 Admin panel", b_back="⬅️ Orqaga",
        welcome="Salom, {name}! ♟ Shaxmat botiga xush kelibsiz.\nQuyidagi tugmalardan birini tanlang 👇",
        play="Saytga o'tish uchun tugmani bosing 👇", open="🌐 Saytni ochish",
        invite="Do'stlaringizni taklif qiling! Har bir do'st uchun {pts} ball olasiz.\n\nSizning havolangiz:\n{link}",
        share="📤 Ulashish", share_text="Men bilan shaxmat o'ynang! ♟",
        rating="🏆 <b>Top 10</b>\n\n{rows}", rating_empty="Hozircha reyting bo'sh.",
        tour="📅 <b>Turnirlar</b>\n\n{rows}", tour_empty="Hozircha turnir e'lonlari yo'q.",
        ref="🎁 Taklif qilgan do'stlaringiz: <b>{n}</b>\n⭐ Ballaringiz: <b>{pts}</b>",
        lang="Tilni tanlang 👇", lang_set="✅ Til o'zgartirildi.",
        new_ref="🎉 Havolangiz orqali yangi do'st qo'shildi! +{pts} ball",
    ),
    "ru": dict(
        b_play="♟ Играть", b_invite="🤝 Позвать друга", b_rating="🏆 Рейтинг",
        b_tour="📅 Турниры", b_ref="🎁 Мои приглашения", b_lang="🌐 Язык",
        b_admin="🛠 Админ панель", b_back="⬅️ Назад",
        welcome="Привет, {name}! ♟ Добро пожаловать в шахматный бот.\nВыберите кнопку ниже 👇",
        play="Нажмите кнопку, чтобы перейти на сайт 👇", open="🌐 Открыть сайт",
        invite="Приглашайте друзей! За каждого друга вы получите {pts} баллов.\n\nВаша ссылка:\n{link}",
        share="📤 Поделиться", share_text="Сыграй со мной в шахматы! ♟",
        rating="🏆 <b>Топ 10</b>\n\n{rows}", rating_empty="Рейтинг пока пуст.",
        tour="📅 <b>Турниры</b>\n\n{rows}", tour_empty="Объявлений о турнирах пока нет.",
        ref="🎁 Приглашено друзей: <b>{n}</b>\n⭐ Ваши баллы: <b>{pts}</b>",
        lang="Выберите язык 👇", lang_set="✅ Язык изменён.",
        new_ref="🎉 По вашей ссылке пришёл новый друг! +{pts} баллов",
    ),
    "en": dict(
        b_play="♟ Play", b_invite="🤝 Invite a friend", b_rating="🏆 Rating",
        b_tour="📅 Tournaments", b_ref="🎁 My invites", b_lang="🌐 Language",
        b_admin="🛠 Admin panel", b_back="⬅️ Back",
        welcome="Hi, {name}! ♟ Welcome to the chess bot.\nChoose a button below 👇",
        play="Tap the button to open the site 👇", open="🌐 Open site",
        invite="Invite your friends! You get {pts} points for each friend.\n\nYour link:\n{link}",
        share="📤 Share", share_text="Play chess with me! ♟",
        rating="🏆 <b>Top 10</b>\n\n{rows}", rating_empty="The rating is empty for now.",
        tour="📅 <b>Tournaments</b>\n\n{rows}", tour_empty="No tournament announcements yet.",
        ref="🎁 Friends invited: <b>{n}</b>\n⭐ Your points: <b>{pts}</b>",
        lang="Choose a language 👇", lang_set="✅ Language changed.",
        new_ref="🎉 A new friend joined with your link! +{pts} points",
    ),
}
LANGS = {"🇺🇿 O'zbekcha": "uz", "🇷🇺 Русский": "ru", "🇬🇧 English": "en"}
ADMIN_BTNS = {
    "stats": "📊 Statistika", "cast": "📢 Hammaga xabar", "add": "➕ Turnir qo'shish",
    "clear": "🗑 Turnirlarni tozalash", "pts": "⭐ Ball berish",
}


class Cast(StatesGroup):
    msg = State()


class AddTour(StatesGroup):
    text = State()


class GivePts(StatesGroup):
    data = State()


# ---------- Yordamchi funksiyalar ----------
async def lang_of(uid):
    return await pool.fetchval("SELECT lang FROM chess_users WHERE id=$1", uid) or "uz"


async def tr(uid, key, **kw):
    return T[await lang_of(uid)][key].format(**kw)


def key_of(text):
    for L in T.values():
        for k, v in L.items():
            if k.startswith("b_") and v == text:
                return k
    return None


async def register(uid, name, inviter=None):
    """Yangi foydalanuvchini qo'shadi. Taklif qilgan odam bo'lsa, uning ID sini qaytaradi."""
    valid = None
    if inviter and inviter != uid and await pool.fetchval("SELECT 1 FROM chess_users WHERE id=$1", inviter):
        valid = inviter
    new = await pool.fetchval(
        "INSERT INTO chess_users(id, name, invited_by) VALUES($1,$2,$3) "
        "ON CONFLICT (id) DO NOTHING RETURNING id", uid, name, valid)
    if new and valid:
        await pool.execute("UPDATE chess_users SET points=points+$1 WHERE id=$2", REF_POINTS, valid)
        return valid
    return None


async def menu(uid):
    L = T[await lang_of(uid)]
    kb = ReplyKeyboardBuilder()
    for k in ("b_play", "b_invite", "b_rating", "b_tour", "b_ref", "b_lang"):
        kb.button(text=L[k])
    if uid in ADMIN_IDS:
        kb.button(text=L["b_admin"])
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)


def admin_menu():
    kb = ReplyKeyboardBuilder()
    for t in ADMIN_BTNS.values():
        kb.button(text=t)
    kb.button(text=T["uz"]["b_back"])
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)


def back_menu():
    kb = ReplyKeyboardBuilder()
    kb.button(text=T["uz"]["b_back"])
    return kb.as_markup(resize_keyboard=True)


def lang_menu():
    kb = ReplyKeyboardBuilder()
    for t in LANGS:
        kb.button(text=t)
    kb.button(text=T["uz"]["b_back"])
    kb.adjust(1)
    return kb.as_markup(resize_keyboard=True)


async def send_all(send):
    ok = 0
    for r in await pool.fetch("SELECT id FROM chess_users"):
        uid = r["id"]
        try:
            await send(uid)
            ok += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    return ok


router = Router()


# ---------- /start (havola orqali kirish ham shu yerda) ----------
@router.message(CommandStart())
async def start(m: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    uid = m.from_user.id
    inviter = None
    if command.args and command.args.startswith("ref_"):
        try:
            inviter = int(command.args[4:])
        except ValueError:
            pass
    rewarded = await register(uid, m.from_user.full_name, inviter)
    if rewarded:
        try:
            await m.bot.send_message(rewarded, await tr(rewarded, "new_ref", pts=REF_POINTS))
        except Exception:
            pass
    await m.answer(await tr(uid, "welcome", name=html.escape(m.from_user.full_name)), reply_markup=await menu(uid))


# ---------- Admin tugmalari ----------
IS_ADMIN = F.from_user.id.in_(ADMIN_IDS)


@router.message(StateFilter(None), IS_ADMIN, F.text == ADMIN_BTNS["stats"])
async def a_stats(m: Message):
    users = await pool.fetchval("SELECT COUNT(*) FROM chess_users")
    refs = await pool.fetchval("SELECT COUNT(*) FROM chess_users WHERE invited_by IS NOT NULL")
    tours = await pool.fetchval("SELECT COUNT(*) FROM chess_tournaments")
    await m.answer(f"📊 <b>Statistika</b>\n\n👥 Foydalanuvchilar: {users}\n🤝 Taklif orqali: {refs}\n📅 Turnirlar: {tours}")


@router.message(StateFilter(None), IS_ADMIN, F.text == ADMIN_BTNS["cast"])
async def a_cast(m: Message, state: FSMContext):
    await state.set_state(Cast.msg)
    await m.answer("📢 Hammaga yuboriladigan xabarni yozing:", reply_markup=back_menu())


@router.message(StateFilter(None), IS_ADMIN, F.text == ADMIN_BTNS["add"])
async def a_add(m: Message, state: FSMContext):
    await state.set_state(AddTour.text)
    await m.answer("📅 Turnir e'lonini yozing (sana, vaqt, joy):", reply_markup=back_menu())


@router.message(StateFilter(None), IS_ADMIN, F.text == ADMIN_BTNS["clear"])
async def a_clear(m: Message):
    await pool.execute("DELETE FROM chess_tournaments")
    await m.answer("🗑 Turnirlar tozalandi.", reply_markup=admin_menu())


@router.message(StateFilter(None), IS_ADMIN, F.text == ADMIN_BTNS["pts"])
async def a_pts(m: Message, state: FSMContext):
    await state.set_state(GivePts.data)
    await m.answer("⭐ Foydalanuvchi ID va ballni yozing.\nMasalan: <code>123456789 20</code>", reply_markup=back_menu())


async def cancelled(m: Message, state: FSMContext):
    if key_of(m.text or "") == "b_back":
        await state.clear()
        await m.answer("↩️", reply_markup=admin_menu())
        return True
    return False


@router.message(Cast.msg, IS_ADMIN)
async def do_cast(m: Message, state: FSMContext):
    if await cancelled(m, state):
        return
    await state.clear()
    n = await send_all(lambda uid: m.copy_to(uid))
    await m.answer(f"✅ {n} ta foydalanuvchiga yuborildi.", reply_markup=admin_menu())


@router.message(AddTour.text, IS_ADMIN, F.text)
async def do_add(m: Message, state: FSMContext):
    if await cancelled(m, state):
        return
    await state.clear()
    await pool.execute("INSERT INTO chess_tournaments(text) VALUES($1)", m.text)
    body = "📅 <b>Yangi turnir!</b>\n\n" + html.escape(m.text)
    n = await send_all(lambda uid: m.bot.send_message(uid, body))
    await m.answer(f"✅ Saqlandi va {n} ta foydalanuvchiga yuborildi.", reply_markup=admin_menu())


@router.message(GivePts.data, IS_ADMIN, F.text)
async def do_pts(m: Message, state: FSMContext):
    if await cancelled(m, state):
        return
    try:
        uid_s, pts_s = m.text.split()
        uid, pts = int(uid_s), int(pts_s)
    except ValueError:
        await m.answer("❗ Format: <code>123456789 20</code>")
        return
    done = await pool.execute("UPDATE chess_users SET points=points+$1 WHERE id=$2", pts, uid)
    if done == "UPDATE 0":
        await m.answer("❗ Bunday foydalanuvchi topilmadi.")
        return
    await state.clear()
    await m.answer("✅ Ball qo'shildi.", reply_markup=admin_menu())


# ---------- Oddiy foydalanuvchi tugmalari ----------
@router.message(StateFilter(None), F.text)
async def buttons(m: Message):
    uid = m.from_user.id
    await register(uid, m.from_user.full_name)

    if m.text in LANGS:
        await pool.execute("UPDATE chess_users SET lang=$1 WHERE id=$2", LANGS[m.text], uid)
        await m.answer(await tr(uid, "lang_set"), reply_markup=await menu(uid))
        return

    k = key_of(m.text)
    if k == "b_play":
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=await tr(uid, "open"), url=SITE_URL)]])
        await m.answer(await tr(uid, "play"), reply_markup=kb)

    elif k == "b_invite":
        me = await m.bot.me()
        link = f"https://t.me/{me.username}?start=ref_{uid}"
        share = f"https://t.me/share/url?url={quote(link)}&text={quote(await tr(uid, 'share_text'))}"
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=await tr(uid, "share"), url=share)]])
        await m.answer(await tr(uid, "invite", pts=REF_POINTS, link=link), reply_markup=kb)

    elif k == "b_rating":
        rows = await pool.fetch("SELECT name, points FROM chess_users WHERE points>0 ORDER BY points DESC LIMIT 10")
        if not rows:
            await m.answer(await tr(uid, "rating_empty"))
            return
        icons = ["🥇", "🥈", "🥉"] + [f"{i}." for i in range(4, 11)]
        text = "\n".join(f"{icons[i]} {html.escape(n or '—')} — {p} ⭐" for i, (n, p) in enumerate((r["name"], r["points"]) for r in rows))
        await m.answer(await tr(uid, "rating", rows=text))

    elif k == "b_tour":
        rows = await pool.fetch("SELECT text FROM chess_tournaments ORDER BY id DESC LIMIT 10")
        if not rows:
            await m.answer(await tr(uid, "tour_empty"))
            return
        text = "\n\n".join("• " + html.escape(r["text"]) for r in rows)
        await m.answer(await tr(uid, "tour", rows=text))

    elif k == "b_ref":
        n = await pool.fetchval("SELECT COUNT(*) FROM chess_users WHERE invited_by=$1", uid)
        pts = await pool.fetchval("SELECT points FROM chess_users WHERE id=$1", uid)
        await m.answer(await tr(uid, "ref", n=n, pts=pts))

    elif k == "b_lang":
        await m.answer(await tr(uid, "lang"), reply_markup=lang_menu())

    elif k == "b_admin" and uid in ADMIN_IDS:
        await m.answer("🛠 Admin panel", reply_markup=admin_menu())

    elif k == "b_back":
        await m.answer("↩️", reply_markup=await menu(uid))


# ---------- Ishga tushirish ----------
async def main():
    await init_db()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)

    if BASE_URL:  # Render: webhook rejimi
        async def on_startup(bot: Bot):
            await bot.set_webhook(f"{BASE_URL}/webhook", secret_token=SECRET, drop_pending_updates=True)

        dp.startup.register(on_startup)
        app = web.Application()
        app.router.add_get("/", lambda r: web.Response(text="ok"))
        SimpleRequestHandler(dp, bot, secret_token=SECRET).register(app, path="/webhook")
        setup_application(app, dp, bot=bot)
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", PORT).start()
        await asyncio.Event().wait()
    else:  # Kompyuterda sinash: polling rejimi
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
