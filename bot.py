import asyncio
import logging
import os
import sqlite3
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import CommandStart
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)

# === НАЛАШТУВАННЯ (підтягуються з Render або значень за замовчуванням) ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "9063152306:AAEKWND69hpIlN4AKEqdxd2z-Fr8Tq9yTEg")
ADMIN_ID = int(os.getenv("ADMIN_ID", "1579458167"))
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/shypuchysh")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://твій-проєкт.onrender.com")
DB_PATH = "bot.db"
PORT = int(os.getenv("PORT", "8080"))

# Пакети поповнення: {id: (кількість_LUD, ціна_в_Stars)}
STARS_PACKS = {
    "pack_100":  (100, 10),
    "pack_500":  (500, 45),
    "pack_1500": (1500, 120),
}

# Варіанти виводу (10 LUD = 1 Star, під подарунки Telegram на 15, 25, 50, 100 зірок)
WITHDRAW_OPTIONS = {
    150: 15,
    250: 25,
    500: 50,
    1000: 100,
}

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


# === БАЗА ДАНИХ ===
def init_db() -> None:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                balance INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS house_bank (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                lud_profit INTEGER DEFAULT 0,
                stars_deposited INTEGER DEFAULT 0
            )
            """
        )
        conn.execute("INSERT OR IGNORE INTO house_bank (id, lud_profit, stars_deposited) VALUES (1, 0, 0)")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS withdrawals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                username TEXT,
                lud_amount INTEGER,
                stars_amount INTEGER,
                status TEXT DEFAULT 'pending'
            )
            """
        )
        conn.commit()


def ensure_user(user_id: int, username: str = "", full_name: str = "Гравець") -> int:
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users (user_id, username, full_name, balance) VALUES (?, ?, ?, 0)",
                (user_id, username, full_name),
            )
            conn.commit()
            return 0
        if username or full_name != "Гравець":
            conn.execute(
                "UPDATE users SET username = ?, full_name = ? WHERE user_id = ?",
                (username, full_name, user_id),
            )
            conn.commit()
        return row[0]


def update_balance_and_bank(
    user_id: int,
    user_delta: int,
    bank_lud_delta: int = 0,
    bank_stars_delta: int = 0,
) -> int:
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("UPDATE users SET balance = balance + ? WHERE user_id = ?", (user_delta, user_id))
        conn.execute(
            "UPDATE house_bank SET lud_profit = lud_profit + ?, stars_deposited = stars_deposited + ? WHERE id = 1",
            (bank_lud_delta, bank_stars_delta),
        )
        conn.commit()
        cur = conn.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
        return cur.fetchone()[0]


# === ТЕЛЕГРАМ БОТ ===
@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    u = message.from_user
    ensure_user(u.id, u.username or "", u.full_name)

    buttons = [[InlineKeyboardButton(text="🎮 Грати", web_app=WebAppInfo(url=WEBAPP_URL))]]
    if CHANNEL_URL.startswith("http"):
        buttons.append([InlineKeyboardButton(text="📢 Наш канал", url=CHANNEL_URL)])

    await message.answer(
        f"👋 Привіт, <b>{u.first_name}</b>!\n\n"
        f"Натискай <b>«Грати»</b>, щоб відкрити <b>qXXice lud</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery) -> None:
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def process_successful_payment(message: Message) -> None:
    payment = message.successful_payment
    if not payment:
        return
    parts = payment.invoice_payload.split(":")
    pack_id = parts[0]
    if pack_id in STARS_PACKS:
        lud_amount, stars_amount = STARS_PACKS[pack_id]
        u = message.from_user
        ensure_user(u.id, u.username or "", u.full_name)
        new_bal = update_balance_and_bank(u.id, user_delta=lud_amount, bank_stars_delta=stars_amount)
        await message.answer(
            f"✅ <b>Оплата пройшла успішно!</b>\n"
            f"Нараховано: <b>+{lud_amount} LUD</b>\n"
            f"Твій баланс: <b>{new_bal} LUD</b>"
        )


# === ПІДТВЕРДЖЕННЯ ЗАЯВКИ НА ВИВІД (АВТО-GIFT) ===
@dp.callback_query(F.data.startswith("wd_approve:"))
async def cb_approve_withdraw(callback: CallbackQuery) -> None:
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Немає доступу", show_alert=True)
        return

    wd_id = int(callback.data.split(":")[1])
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT user_id, username, lud_amount, stars_amount, status FROM withdrawals WHERE id = ?",
            (wd_id,),
        ).fetchone()

        if not row or row[4] != "pending":
            await callback.answer("Заявку вже оброблено!", show_alert=True)
            return

        user_id, username, lud_amount, stars_amount, _ = row

        try:
            gifts_obj = await bot.get_available_gifts()
            matching_gifts = [g for g in gifts_obj.gifts if g.star_count == stars_amount]
            if not matching_gifts:
                affordable = [g for g in gifts_obj.gifts if g.star_count <= stars_amount]
                matching_gifts = sorted(affordable, key=lambda x: x.star_count, reverse=True)

            if not matching_gifts:
                await callback.answer("Не знайдено відповідного Gift на цю суму зірок!", show_alert=True)
                return

            chosen_gift = matching_gifts[0]
            await bot.send_gift(
                user_id=user_id,
                gift_id=chosen_gift.id,
                text=f"Вивід {lud_amount} LUD із qXXice lud 🎉",
            )
        except Exception as e:
            await callback.answer(f"Помилка відправки Gift: {e}", show_alert=True)
            return

        conn.execute("UPDATE withdrawals SET status = 'approved' WHERE id = ?", (wd_id,))
        conn.commit()

    await callback.message.edit_text(
        f"✅ <b>Заявку #{wd_id} підтверджено!</b>\n"
        f"Гравець: @{username or user_id}\n"
        f"Списано: <b>{lud_amount} LUD</b> -> відправлено подарунок за <b>{stars_amount} ⭐</b>."
    )
    try:
        await bot.send_message(
            user_id,
            f"🎁 <b>Ваш вивід #{wd_id} схвалено!</b>\n"
            f"Вам надіслано подарунок на <b>{stars_amount} ⭐</b> у профіль. "
            f"Ви можете залишити його або обміняти на зірки прямо у своєму профілі Telegram!",
        )
    except Exception:
        pass
    await callback.answer("Подарунок відправлено!")


@dp.callback_query(F.data.startswith("wd_reject:"))
async def cb_reject_withdraw(callback: CallbackQuery) -> None:
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Немає доступу", show_alert=True)
        return

    wd_id = int(callback.data.split(":")[1])
    with sqlite3.connect(DB_PATH) as conn:
        row = conn.execute(
            "SELECT user_id, username, lud_amount, status FROM withdrawals WHERE id = ?",
            (wd_id,),
        ).fetchone()

        if not row or row[3] != "pending":
            await callback.answer("Заявку вже оброблено!", show_alert=True)
            return

        user_id, username, lud_amount, _ = row
        conn.execute("UPDATE withdrawals SET status = 'rejected' WHERE id = ?", (wd_id,))
        conn.commit()

    update_balance_and_bank(user_id, user_delta=lud_amount)

    await callback.message.edit_text(
        f"❌ <b>Заявку #{wd_id} відхилено.</b>\n"
        f"Гравцю @{username or user_id} повернуто <b>{lud_amount} LUD</b> на баланс."
    )
    try:
        await bot.send_message(
            user_id,
            f"❌ Вашу заявку на вивід #{wd_id} відхилено. <b>{lud_amount} LUD</b> повернуто на баланс.",
        )
    except Exception:
        pass
    await callback.answer("Відхилено")


# === API-СЕРВЕР ДЛЯ САЙТУ (index.html) ===
def cors_headers() -> dict[str, str]:
    return {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Access-Control-Allow-Headers": "Content-Type",
    }


async def handle_options(request: web.Request) -> web.Response:
    return web.Response(headers=cors_headers())


async def api_index(request: web.Request) -> web.FileResponse:
    return web.FileResponse("index.html")


async def api_user(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    username = data.get("username", "")
    full_name = data.get("full_name", "Гравець")
    bal = ensure_user(user_id, username, full_name)
    return web.json_response({"balance": bal}, headers=cors_headers())


async def api_create_invoice(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    pack_id = data["pack_id"]
    if pack_id not in STARS_PACKS:
        return web.json_response({"error": "Невідомий пакет"}, status=400, headers=cors_headers())

    lud_amount, stars_amount = STARS_PACKS[pack_id]
    invoice_link = await bot.create_invoice_link(
        title=f"{lud_amount} LUD",
        description=f"Поповнення балансу qXXice lud на {lud_amount} LUD",
        payload=f"{pack_id}:{user_id}",
        currency="XTR",
        prices=[LabeledPrice(label=f"{lud_amount} LUD", amount=stars_amount)],
    )
    return web.json_response({"invoice_link": invoice_link}, headers=cors_headers())


async def api_spin_result(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    cost = int(data["cost"])
    win = int(data["win"])

    current_bal = ensure_user(user_id)
    if current_bal < cost:
        return web.json_response({"error": "Недостатньо коштів", "balance": current_bal}, status=400, headers=cors_headers())

    net_user = win - cost
    net_bank = cost - win
    new_bal = update_balance_and_bank(user_id, user_delta=net_user, bank_lud_delta=net_bank)
    return web.json_response({"balance": new_bal}, headers=cors_headers())


async def api_withdraw(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    username = data.get("username", "")
    lud_amount = int(data["lud_amount"])

    if lud_amount not in WITHDRAW_OPTIONS:
        return web.json_response({"error": "Оберіть доступний номінал виводу"}, status=400, headers=cors_headers())

    stars_amount = WITHDRAW_OPTIONS[lud_amount]
    current_bal = ensure_user(user_id, username)
    if current_bal < lud_amount:
        return web.json_response({"error": "Недостатньо LUD на балансі"}, status=400, headers=cors_headers())

    new_bal = update_balance_and_bank(user_id, user_delta=-lud_amount)
    with sqlite3.connect(DB_PATH) as conn:
        cur = conn.execute(
            "INSERT INTO withdrawals (user_id, username, lud_amount, stars_amount) VALUES (?, ?, ?, ?)",
            (user_id, username, lud_amount, stars_amount),
        )
        wd_id = cur.lastrowid
        conn.commit()

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="✅ Підтвердити (відправити Gift)", callback_data=f"wd_approve:{wd_id}"),
                InlineKeyboardButton(text="❌ Відхилити", callback_data=f"wd_reject:{wd_id}"),
            ]
        ]
    )
    await bot.send_message(
        ADMIN_ID,
        f"💸 <b>Нова заявка на вивід #{wd_id}</b>\n\n"
        f"👤 Гравець: @{username or 'без_юзернейму'} (<code>{user_id}</code>)\n"
        f"💎 Сума: <b>{lud_amount} LUD</b> -> <b>{stars_amount} ⭐</b> (Gift)",
        reply_markup=kb,
    )

    return web.json_response({"balance": new_bal, "wd_id": wd_id}, headers=cors_headers())


async def main() -> None:
    init_db()

    app = web.Application()
    app.router.add_route("OPTIONS", "/{tail:.*}", handle_options)
    app.router.add_get("/", api_index)
    app.router.add_post("/api/user", api_user)
    app.router.add_post("/api/create_invoice", api_create_invoice)
    app.router.add_post("/api/spin", api_spin_result)
    app.router.add_post("/api/withdraw", api_withdraw)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logging.info(f"Веб-сервер запущено на порту {PORT}")

    await bot.set_my_commands([BotCommand(command="start", description="Запустити бота")])
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())