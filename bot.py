import asyncio
import json
import logging
import os
import random
from aiohttp import web
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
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
import psycopg

# === НАЛАШТУВАННЯ ===
BOT_TOKEN = os.getenv("BOT_TOKEN", "8803428469:AAH55uZ2Gdb0C0RPaC8qh7RPqBeTvbdR0QM").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "1579458167"))
CHANNEL_URL = os.getenv("CHANNEL_URL", "https://t.me/shypuchysh").strip()
CHANNEL_CHAT_ID = os.getenv("CHANNEL_CHAT_ID", "@shypuchysh").strip()
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://qxxice-lud.onrender.com").strip().rstrip("/")
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()

CHANNEL_TASK_ID = "sub_shypuchysh"
CHANNEL_TASK_REWARD = 25

INVITE_TASK_ID = "invite_5_friends"
INVITE_TASK_TARGET = 5
INVITE_TASK_REWARD = 25

PORT = int(os.getenv("PORT", "8080"))
BOT_USERNAME = "qxxice_bot"

# Поповнення: 10 LUD = 1 ⭐
STARS_PACKS = {
    "pack_100": (100, 10),
    "pack_500": (500, 50),
    "pack_1200": (1200, 120),
}

# Вивід: 12 LUD = 1 ⭐
WITHDRAW_OPTIONS = {
    180: 15,
    300: 25,
    600: 50,
    1200: 100,
}

# Серверна конфігурація кейсів (ціни та пул випадінь)
SERVER_CASES = {
    "classic_case": {
        "price": 50,
        "items": [
            (20, 60.0),
            (50, 26.0),
            (100, 10.0),
            (200, 3.0),
            (350, 0.7),
            (500, 0.3),
        ],
    },
    "winter_case": {
        "price": 75,
        "items": [
            (30, 45.0),
            (60, 28.0),
            (105, 15.0),
            (160, 8.5),
            (250, 2.8),
            (335, 0.7),
        ],
    },
}

# Апгрейдер: ~48% на x2, плавно спадає до 0.5% на x50
UPG_MIN_BET = 1
UPG_MAX_MULT = 50
UPG_MIN_CHANCE = 0.5
UPG_MAX_CHANCE = 85.0
UPG_EDGE = 0.96

# Міни (Mines): динамічне поле залежно від кількості мін, RTP 83% + ліміти ставки/виплати
MINES_GRID_SIZE = 25
MINES_MIN_BET = 20
MINES_MAX_BET = 200
MINES_MAX_PAYOUT_MULT = 10
MINES_EDGE = 0.83
MINES_CONFIG = {
    3: 9,    # 3x3
    5: 16,   # 4x4
    10: 25,  # 5x5
    15: 36,  # 6x6
}

# Сліпий Торг (Blind Trade): RTP 80% + порожні слоти 0 LUD
BLIND_MIN_BET = 25
BLIND_MAX_BET = 300
BLIND_RTP = 0.80

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("qxxice_bot")

bot = Bot(token=BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()


def roll_server_case_win(case_id: str, count: int) -> tuple[int, int]:
    cfg = SERVER_CASES[case_id]
    price = int(cfg["price"]) * count
    items = cfg["items"]
    total_weight = sum(w for _, w in items)
    total_win = 0
    for _ in range(count):
        rnd = random.uniform(0.0, total_weight)
        acc = 0.0
        picked = items[0][0]
        for amount, weight in items:
            acc += weight
            if rnd <= acc:
                picked = amount
                break
        total_win += picked
    return price, total_win


def calc_upgrade_chance(bet: int, target: int) -> float:
    mult = target / bet
    if mult <= 1.0:
        return 0.0
    if mult <= 2.0:
        raw = 50.0 * UPG_EDGE
    else:
        raw = (50.0 * ((2.0 / mult) ** 0.996)) * UPG_EDGE
    return round(max(UPG_MIN_CHANCE, min(UPG_MAX_CHANCE, raw)), 2)


def calc_mines_multiplier(mines_count: int, safe_opened: int) -> float:
    grid_size = MINES_CONFIG.get(mines_count, MINES_GRID_SIZE)
    if safe_opened <= 0:
        return 1.0
    fair_prob = 1.0
    for i in range(safe_opened):
        fair_prob *= (grid_size - mines_count - i) / (grid_size - i)
    if fair_prob <= 0:
        return 1.0
    return round((1.0 / fair_prob) * MINES_EDGE, 2)


def calc_mines_payout(bet: int, mult: float) -> int:
    return min(int(bet * mult), bet * MINES_MAX_PAYOUT_MULT)


def _generate_blind_pack(bet: int) -> tuple[list[dict], int, str]:
    pool = [
        ("💨", "Пусто", 0.0, 22),
        ("🧊", "Крижинка", 0.14, 36),
        ("🧦", "Шкарпетка", 0.28, 22),
        ("🔔", "Дзвіночок", 0.55, 11),
        ("🕯️", "Свічка", 1.05, 6),
        ("🎄", "Ялинка", 2.40, 3),
    ]
    cards = []
    total_w = sum(w for _, _, _, w in pool)
    for _ in range(3):
        r = random.uniform(0, total_w)
        acc = 0.0
        chosen = pool[0]
        for icon, label, mult, w in pool:
            acc += w
            if r <= acc:
                chosen = (icon, label, mult, w)
                break
        amt = 0 if chosen[2] == 0.0 else max(1, int(round(bet * chosen[2] * random.uniform(0.8, 1.12))))
        cards.append({"icon": chosen[0], "label": chosen[1], "amount": amt})

    total_cards = sum(c["amount"] for c in cards)
    target_ev = bet * BLIND_RTP
    offer = int(
        max(
            5,
            min(
                round(bet * 1.05),
                min(total_cards * 0.9 + 5, target_ev * random.uniform(0.75, 1.15)),
            ),
        )
    )

    max_amt = max(c["amount"] for c in cards)
    if max_amt >= bet * 1.8:
        hint = "🔥 У паку є рідкісний дроп"
    elif total_cards < bet * 0.7:
        hint = "🧊 Пак виглядає слабко"
    elif offer < bet * 0.8:
        hint = "💼 Банк тисне низьким оффером"
    else:
        hint = "❄️ Сліпий сигнал: ризик високий"

    return cards, offer, hint


# === БАЗА ДАНИХ (POSTGRESQL З ПЕРЕВИКОРИСТАННЯМ З'ЄДНАННЯ) ===
_db_conn: psycopg.Connection | None = None
_db_lock = asyncio.Lock()


def get_conn() -> psycopg.Connection:
    global _db_conn
    if not DATABASE_URL:
        raise RuntimeError("Не задано змінну середовища DATABASE_URL для підключення до PostgreSQL.")
    if _db_conn is None or _db_conn.closed:
        _db_conn = psycopg.connect(DATABASE_URL, autocommit=False)
        return _db_conn
    try:
        with _db_conn.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception:
        try:
            _db_conn.close()
        except Exception:
            pass
        _db_conn = psycopg.connect(DATABASE_URL, autocommit=False)
    return _db_conn


def init_db() -> None:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id BIGINT PRIMARY KEY,
                    username TEXT,
                    full_name TEXT,
                    balance BIGINT DEFAULT 0
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS house_bank (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    lud_profit BIGINT DEFAULT 0,
                    stars_deposited BIGINT DEFAULT 0
                )
                """
            )
            cur.execute(
                """
                INSERT INTO house_bank (id, lud_profit, stars_deposited)
                VALUES (1, 0, 0)
                ON CONFLICT (id) DO NOTHING
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS withdrawals (
                    id BIGSERIAL PRIMARY KEY,
                    user_id BIGINT,
                    username TEXT,
                    lud_amount BIGINT,
                    stars_amount BIGINT,
                    status TEXT DEFAULT 'pending'
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS completed_tasks (
                    user_id BIGINT,
                    task_id TEXT,
                    PRIMARY KEY (user_id, task_id)
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS referrals (
                    invited_user_id BIGINT PRIMARY KEY,
                    inviter_user_id BIGINT
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS star_payments (
                    charge_id TEXT PRIMARY KEY,
                    user_id BIGINT,
                    pack_id TEXT,
                    lud_amount BIGINT,
                    stars_amount BIGINT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS mines_games (
                    user_id BIGINT PRIMARY KEY,
                    bet BIGINT NOT NULL,
                    mines_count INTEGER NOT NULL,
                    mines_positions TEXT NOT NULL,
                    opened_cells TEXT DEFAULT '',
                    status TEXT DEFAULT 'active'
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS blind_trades (
                    user_id BIGINT PRIMARY KEY,
                    bet BIGINT NOT NULL,
                    cards_json TEXT NOT NULL,
                    offer BIGINT NOT NULL,
                    hint TEXT NOT NULL,
                    status TEXT DEFAULT 'active'
                )
                """
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def ensure_user(user_id: int, username: str = "", full_name: str = "Гравець") -> tuple[int, bool]:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT balance FROM users WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "INSERT INTO users (user_id, username, full_name, balance) VALUES (%s, %s, %s, 0)",
                    (user_id, username, full_name),
                )
                conn.commit()
                return 0, True

            if username or (full_name and full_name != "Гравець"):
                cur.execute(
                    """
                    UPDATE users
                    SET username = CASE WHEN %s != '' THEN %s ELSE username END,
                        full_name = CASE WHEN %s != 'Гравець' AND %s != '' THEN %s ELSE full_name END
                    WHERE user_id = %s
                    """,
                    (username, username, full_name, full_name, full_name, user_id),
                )
                conn.commit()
            return int(row[0]), False
    except Exception:
        conn.rollback()
        raise


def register_referral(invited_user_id: int, inviter_user_id: int) -> bool:
    if invited_user_id == inviter_user_id:
        return False
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM users WHERE user_id = %s", (inviter_user_id,))
            if not cur.fetchone():
                return False

            cur.execute(
                """
                INSERT INTO referrals (invited_user_id, inviter_user_id)
                VALUES (%s, %s)
                ON CONFLICT (invited_user_id) DO NOTHING
                """,
                (invited_user_id, inviter_user_id),
            )
            inserted = cur.rowcount > 0
        conn.commit()
        return inserted
    except Exception:
        conn.rollback()
        raise


def get_referrals_count(user_id: int) -> int:
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM referrals WHERE inviter_user_id = %s", (user_id,))
        row = cur.fetchone()
        return int(row[0]) if row else 0


def update_balance_and_bank(
    user_id: int,
    user_delta: int,
    bank_lud_delta: int = 0,
    bank_stars_delta: int = 0,
) -> int:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET balance = GREATEST(0, balance + %s) WHERE user_id = %s",
                (user_delta, user_id),
            )
            cur.execute(
                """
                UPDATE house_bank
                SET lud_profit = lud_profit + %s, stars_deposited = stars_deposited + %s
                WHERE id = 1
                """,
                (bank_lud_delta, bank_stars_delta),
            )
            cur.execute("SELECT balance FROM users WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
        conn.commit()
        return int(row[0]) if row else 0
    except Exception:
        conn.rollback()
        raise


def set_user_balance(user_id: int, new_balance: int) -> int:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE users SET balance = %s WHERE user_id = %s",
                (max(0, new_balance), user_id),
            )
            cur.execute("SELECT balance FROM users WHERE user_id = %s", (user_id,))
            row = cur.fetchone()
        conn.commit()
        return int(row[0]) if row else 0
    except Exception:
        conn.rollback()
        raise


def has_completed_task(user_id: int, task_id: str) -> bool:
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM completed_tasks WHERE user_id = %s AND task_id = %s",
            (user_id, task_id),
        )
        return cur.fetchone() is not None


def mark_task_completed(user_id: int, task_id: str) -> None:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO completed_tasks (user_id, task_id)
                VALUES (%s, %s)
                ON CONFLICT (user_id, task_id) DO NOTHING
                """,
                (user_id, task_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


# === КОМАНДИ БОТА ===
@dp.message(CommandStart())
async def cmd_start(message: Message) -> None:
    u = message.from_user
    if not u:
        return
    _, is_new = ensure_user(u.id, u.username or "", u.full_name)

    parts = (message.text or "").split(maxsplit=1)
    if is_new and len(parts) > 1 and parts[1].startswith("ref_"):
        raw_ref = parts[1][4:]
        if raw_ref.isdigit():
            inviter_id = int(raw_ref)
            if register_referral(u.id, inviter_id):
                total_refs = get_referrals_count(inviter_id)
                try:
                    await bot.send_message(
                        inviter_id,
                        f"👥 За вашим посиланням приєднався новий друг! Прогрес: <b>{total_refs}/{INVITE_TASK_TARGET}</b>.",
                    )
                except Exception:
                    pass

    buttons = [[InlineKeyboardButton(text="🎮 Грати", web_app=WebAppInfo(url=WEBAPP_URL))]]
    if CHANNEL_URL.startswith("http"):
        buttons.append([InlineKeyboardButton(text="📢 Наш канал", url=CHANNEL_URL)])

    await message.answer(
        f"👋 Привіт, <b>{u.first_name}</b>!\n\n"
        f"Натискай <b>«Грати»</b>, щоб відкрити <b>qXXice lud</b>:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


# === АДМІН-КОМАНДИ ===
@dp.message(Command("add_lud"))
async def cmd_add_lud(message: Message) -> None:
    if not message.from_user or message.from_user.id != ADMIN_ID:
        return

    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Використання: <code>/add_lud USER_ID СУМА</code>")
        return

    try:
        target_id = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        await message.answer("❌ <code>USER_ID</code> та <code>СУМА</code> мають бути числами.")
        return

    ensure_user(target_id)
    new_bal = update_balance_and_bank(target_id, user_delta=amount)
    await message.answer(f"✅ Користувачу <code>{target_id}</code> нараховано <b>{amount:+} LUD</b>. Баланс: <b>{new_bal} LUD</b>.")
    try:
        if amount > 0:
            await bot.send_message(
                target_id,
                f"💎 Вам нараховано <b>+{amount} LUD</b> адміністратором!\nПоточний баланс: <b>{new_bal} LUD</b>.",
            )
    except Exception:
        pass


@dp.message(Command("set_lud"))
async def cmd_set_lud(message: Message) -> None:
    if not message.from_user or message.from_user.id != ADMIN_ID:
        return

    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Використання: <code>/set_lud USER_ID НОВИЙ_БАЛАНС</code>")
        return

    try:
        target_id = int(parts[1])
        balance_val = int(parts[2])
    except ValueError:
        await message.answer("❌ Значення мають бути цілими числами.")
        return

    ensure_user(target_id)
    new_bal = set_user_balance(target_id, balance_val)
    await message.answer(f"✅ Баланс <code>{target_id}</code> встановлено на <b>{new_bal} LUD</b>.")


@dp.message(Command("stats"))
async def cmd_stats(message: Message) -> None:
    if not message.from_user or message.from_user.id != ADMIN_ID:
        return

    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM users")
        users_count = cur.fetchone()[0]
        cur.execute("SELECT COALESCE(SUM(balance), 0) FROM users")
        total_lud = cur.fetchone()[0]
        cur.execute("SELECT lud_profit, stars_deposited FROM house_bank WHERE id = 1")
        bank = cur.fetchone()
        cur.execute("SELECT user_id, username, balance FROM users ORDER BY balance DESC LIMIT 10")
        top_users = cur.fetchall()

    lines = [
        "📊 <b>Статистика qXXice lud</b>",
        f"👥 Гравців у базі: <b>{users_count}</b>",
        f"💎 Сумарний баланс гравців: <b>{total_lud} LUD</b>",
        f"🏦 Профіт банку: <b>{bank[0]} LUD</b> | Депозити: <b>{bank[1]} ⭐</b>",
        "\n<b>Топ гравців:</b>",
    ]
    for uid, uname, bal in top_users:
        tag = f"@{uname}" if uname else f"<code>{uid}</code>"
        lines.append(f"• {tag} (<code>{uid}</code>): <b>{bal} LUD</b>")

    await message.answer("\n".join(lines))


# === ОПЛАТА TELEGRAM STARS ===
@dp.pre_checkout_query()
async def process_pre_checkout(pre_checkout_query: PreCheckoutQuery) -> None:
    await pre_checkout_query.answer(ok=True)


@dp.message(F.successful_payment)
async def process_successful_payment(message: Message) -> None:
    payment = message.successful_payment
    u = message.from_user
    if not payment or not u:
        return

    parts = payment.invoice_payload.split(":")
    pack_id = parts[0]
    target_user_id = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else u.id

    if pack_id not in STARS_PACKS:
        return

    lud_amount, stars_amount = STARS_PACKS[pack_id]
    charge_id = payment.telegram_payment_charge_id

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM star_payments WHERE charge_id = %s", (charge_id,))
            if cur.fetchone():
                return
            cur.execute(
                """
                INSERT INTO star_payments (charge_id, user_id, pack_id, lud_amount, stars_amount)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (charge_id, target_user_id, pack_id, lud_amount, stars_amount),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    ensure_user(target_user_id, u.username or "", u.full_name)
    new_bal = update_balance_and_bank(
        target_user_id,
        user_delta=lud_amount,
        bank_stars_delta=stars_amount,
    )

    await message.answer(
        f"✅ <b>Оплата пройшла успішно!</b>\n"
        f"Нараховано: <b>+{lud_amount} LUD</b>\n"
        f"Твій баланс: <b>{new_bal} LUD</b>"
    )
    try:
        await bot.send_message(
            ADMIN_ID,
            f"⭐ <b>Нове поповнення Stars!</b>\n"
            f"Гравець: @{u.username or 'без_юзернейму'} (<code>{target_user_id}</code>)\n"
            f"Оплачено: <b>{stars_amount} ⭐</b> → нараховано <b>{lud_amount} LUD</b>",
        )
    except Exception:
        pass


# === ПІДТВЕРДЖЕННЯ ЗАЯВКИ НА ВИВІД ===
@dp.callback_query(F.data.startswith("wd_approve:"))
async def cb_approve_withdraw(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id != ADMIN_ID:
        await callback.answer("Немає доступу", show_alert=True)
        return

    wd_id = int(callback.data.split(":")[1])
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, username, lud_amount, stars_amount, status FROM withdrawals WHERE id = %s",
                (wd_id,),
            )
            row = cur.fetchone()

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

            cur.execute("UPDATE withdrawals SET status = 'approved' WHERE id = %s", (wd_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    if callback.message:
        await callback.message.edit_text(
            f"✅ <b>Заявку #{wd_id} підтверджено!</b>\n"
            f"Гравець: @{username or user_id}\n"
            f"Списано: <b>{lud_amount} LUD</b> → відправлено подарунок за <b>{stars_amount} ⭐</b>."
        )
    try:
        await bot.send_message(
            user_id,
            f"🎁 <b>Ваш вивід #{wd_id} схвалено!</b>\nВам надіслано подарунок на <b>{stars_amount} ⭐</b> у профіль.",
        )
    except Exception:
        pass
    await callback.answer("Подарунок відправлено!")


@dp.callback_query(F.data.startswith("wd_reject:"))
async def cb_reject_withdraw(callback: CallbackQuery) -> None:
    if not callback.from_user or callback.from_user.id != ADMIN_ID:
        await callback.answer("Немає доступу", show_alert=True)
        return

    wd_id = int(callback.data.split(":")[1])
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT user_id, username, lud_amount, status FROM withdrawals WHERE id = %s",
                (wd_id,),
            )
            row = cur.fetchone()

            if not row or row[3] != "pending":
                await callback.answer("Заявку вже оброблено!", show_alert=True)
                return

            user_id, username, lud_amount, _ = row
            cur.execute("UPDATE withdrawals SET status = 'rejected' WHERE id = %s", (wd_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    update_balance_and_bank(user_id, user_delta=lud_amount)

    if callback.message:
        await callback.message.edit_text(
            f"❌ <b>Заявку #{wd_id} відхилено.</b>\nГравцю @{username or user_id} повернуто <b>{lud_amount} LUD</b> на баланс."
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
    async with _db_lock:
        bal, _ = await asyncio.to_thread(ensure_user, user_id, username, full_name)
        ch_done = await asyncio.to_thread(has_completed_task, user_id, CHANNEL_TASK_ID)
        inv_done = await asyncio.to_thread(has_completed_task, user_id, INVITE_TASK_ID)
        refs = await asyncio.to_thread(get_referrals_count, user_id)
    return web.json_response(
        {
            "balance": bal,
            "bot_username": BOT_USERNAME,
            "channel_task_completed": ch_done,
            "invite_task_completed": inv_done,
            "referrals_count": refs,
        },
        headers=cors_headers(),
    )


async def api_claim_channel_task(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    username = data.get("username", "")
    full_name = data.get("full_name", "Гравець")
    async with _db_lock:
        bal, _ = await asyncio.to_thread(ensure_user, user_id, username, full_name)
        done = await asyncio.to_thread(has_completed_task, user_id, CHANNEL_TASK_ID)

    if done:
        return web.json_response(
            {"error": "Ви вже отримали нагороду за це завдання.", "balance": bal, "completed": True},
            status=400,
            headers=cors_headers(),
        )

    try:
        member = await bot.get_chat_member(chat_id=CHANNEL_CHAT_ID, user_id=user_id)
    except Exception:
        return web.json_response(
            {"error": "Не вдалося перевірити підписку. Переконайтесь, що бот є адміністратором @shypuchysh."},
            status=400,
            headers=cors_headers(),
        )

    if member.status not in {"member", "administrator", "creator"}:
        return web.json_response(
            {"error": "Підписка не знайдена. Спочатку підпишіться на @shypuchysh."},
            status=400,
            headers=cors_headers(),
        )

    async with _db_lock:
        await asyncio.to_thread(mark_task_completed, user_id, CHANNEL_TASK_ID)
        new_bal = await asyncio.to_thread(
            update_balance_and_bank,
            user_id,
            CHANNEL_TASK_REWARD,
            -CHANNEL_TASK_REWARD,
        )
    return web.json_response(
        {"balance": new_bal, "reward": CHANNEL_TASK_REWARD, "completed": True},
        headers=cors_headers(),
    )


async def api_claim_invite_task(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    username = data.get("username", "")
    full_name = data.get("full_name", "Гравець")
    async with _db_lock:
        bal, _ = await asyncio.to_thread(ensure_user, user_id, username, full_name)
        refs_count = await asyncio.to_thread(get_referrals_count, user_id)
        done = await asyncio.to_thread(has_completed_task, user_id, INVITE_TASK_ID)

    if done:
        return web.json_response(
            {
                "error": "Ви вже отримали нагороду за це завдання.",
                "balance": bal,
                "referrals_count": refs_count,
                "completed": True,
            },
            status=400,
            headers=cors_headers(),
        )

    if refs_count < INVITE_TASK_TARGET:
        return web.json_response(
            {
                "error": f"Запрошено {refs_count} з {INVITE_TASK_TARGET} друзів.",
                "referrals_count": refs_count,
                "completed": False,
            },
            status=400,
            headers=cors_headers(),
        )

    async with _db_lock:
        await asyncio.to_thread(mark_task_completed, user_id, INVITE_TASK_ID)
        new_bal = await asyncio.to_thread(
            update_balance_and_bank,
            user_id,
            INVITE_TASK_REWARD,
            -INVITE_TASK_REWARD,
        )
    return web.json_response(
        {
            "balance": new_bal,
            "reward": INVITE_TASK_REWARD,
            "referrals_count": refs_count,
            "completed": True,
        },
        headers=cors_headers(),
    )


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
    case_id = str(data.get("case_id", "classic_case"))
    count = int(data.get("count", 1))

    if case_id not in SERVER_CASES or count not in (1, 2, 5):
        return web.json_response(
            {"error": "Некоректний кейс або кількість"},
            status=400,
            headers=cors_headers(),
        )

    cost, win = roll_server_case_win(case_id, count)
    async with _db_lock:
        current_bal, _ = await asyncio.to_thread(ensure_user, user_id)
        if current_bal < cost:
            return web.json_response(
                {"error": "Недостатньо коштів", "balance": current_bal},
                status=400,
                headers=cors_headers(),
            )

        net_user = win - cost
        net_bank = cost - win
        new_bal = await asyncio.to_thread(update_balance_and_bank, user_id, net_user, net_bank)
    return web.json_response({"balance": new_bal, "cost": cost, "win": win}, headers=cors_headers())


async def api_upgrade(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    bet = int(data["bet"])
    target = int(data["target"])

    if bet < UPG_MIN_BET:
        return web.json_response(
            {"error": f"Мінімальна ставка — {UPG_MIN_BET} LUD."},
            status=400,
            headers=cors_headers(),
        )

    if target <= bet:
        return web.json_response(
            {"error": "Ціль має бути більшою за ставку."},
            status=400,
            headers=cors_headers(),
        )

    max_target = bet * UPG_MAX_MULT
    if target > max_target:
        return web.json_response(
            {
                "error": (
                    f"Максимальна ціль для ставки {bet} LUD — {max_target} LUD (×{UPG_MAX_MULT}, "
                    f"шанс не нижче {UPG_MIN_CHANCE}%)."
                )
            },
            status=400,
            headers=cors_headers(),
        )

    async with _db_lock:
        current_bal, _ = await asyncio.to_thread(ensure_user, user_id)
        if current_bal < bet:
            return web.json_response(
                {"error": "Недостатньо LUD на балансі", "balance": current_bal},
                status=400,
                headers=cors_headers(),
            )

        chance = calc_upgrade_chance(bet, target)
        roll = random.uniform(0.0, 100.0)
        won = roll < chance

        if won:
            new_bal = await asyncio.to_thread(
                update_balance_and_bank,
                user_id,
                target - bet,
                -(target - bet),
            )
            payout = target
        else:
            new_bal = await asyncio.to_thread(
                update_balance_and_bank,
                user_id,
                -bet,
                bet,
            )
            payout = 0

    return web.json_response(
        {
            "won": won,
            "chance": chance,
            "roll": round(roll, 2),
            "payout": payout,
            "balance": new_bal,
        },
        headers=cors_headers(),
    )


# === API МІН (MINES) ===
def _mines_state_sync(user_id: int) -> dict:
    conn = get_conn()
    with conn.cursor() as cur:
        cur.execute(
            "SELECT bet, mines_count, opened_cells, status FROM mines_games WHERE user_id = %s",
            (user_id,),
        )
        row = cur.fetchone()
    if not row or row[3] != "active":
        return {"active": False}

    bet, mines_count, opened_str, _ = row
    opened = [int(x) for x in opened_str.split(",") if x.strip().isdigit()]
    mult = calc_mines_multiplier(mines_count, len(opened))
    payout = calc_mines_payout(int(bet), mult)
    return {
        "active": True,
        "bet": int(bet),
        "mines_count": int(mines_count),
        "grid_size": MINES_CONFIG.get(mines_count, MINES_GRID_SIZE),
        "opened": opened,
        "multiplier": mult,
        "potential_win": payout,
    }


async def api_mines_state(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    async with _db_lock:
        payload = await asyncio.to_thread(_mines_state_sync, user_id)
    return web.json_response(payload, headers=cors_headers())


def _mines_start_sync(user_id: int, bet: int, mines_count: int) -> tuple[int, dict]:
    grid_size = MINES_CONFIG[mines_count]
    current_bal, _ = ensure_user(user_id)
    if current_bal < bet:
        return 400, {"error": "Недостатньо LUD на балансі", "balance": current_bal}

    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT status FROM mines_games WHERE user_id = %s", (user_id,))
            existing = cur.fetchone()
            if existing and existing[0] == "active":
                return 400, {"error": "У вас уже є активна гра. Завершіть її або заберіть виграш."}

            mines_pos = random.sample(range(grid_size), mines_count)
            mines_str = ",".join(map(str, mines_pos))
            cur.execute(
                """
                INSERT INTO mines_games (user_id, bet, mines_count, mines_positions, opened_cells, status)
                VALUES (%s, %s, %s, %s, '', 'active')
                ON CONFLICT (user_id) DO UPDATE SET
                    bet = EXCLUDED.bet,
                    mines_count = EXCLUDED.mines_count,
                    mines_positions = EXCLUDED.mines_positions,
                    opened_cells = '',
                    status = 'active'
                """,
                (user_id, bet, mines_count, mines_str),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    new_bal = update_balance_and_bank(user_id, user_delta=-bet, bank_lud_delta=bet)
    return 200, {
        "balance": new_bal,
        "bet": bet,
        "mines_count": mines_count,
        "grid_size": grid_size,
        "opened": [],
        "multiplier": 1.0,
        "potential_win": calc_mines_payout(bet, 1.0),
    }


async def api_mines_start(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    bet = int(data["bet"])
    mines_count = int(data["mines_count"])

    if bet < MINES_MIN_BET:
        return web.json_response({"error": f"Мінімальна ставка — {MINES_MIN_BET} LUD."}, status=400, headers=cors_headers())
    if bet > MINES_MAX_BET:
        return web.json_response({"error": f"Максимальна ставка — {MINES_MAX_BET} LUD."}, status=400, headers=cors_headers())
    if mines_count not in MINES_CONFIG:
        return web.json_response({"error": "Оберіть 3, 5, 10 або 15 мін."}, status=400, headers=cors_headers())

    async with _db_lock:
        status, payload = await asyncio.to_thread(_mines_start_sync, user_id, bet, mines_count)
    return web.json_response(payload, status=status, headers=cors_headers())


def _mines_open_sync(user_id: int, cell: int) -> tuple[int, dict]:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT bet, mines_count, mines_positions, opened_cells, status FROM mines_games WHERE user_id = %s",
                (user_id,),
            )
            row = cur.fetchone()
            if not row or row[4] != "active":
                return 400, {"error": "Немає активної гри."}

            bet, mines_count, mines_str, opened_str, _ = row
            grid_size = MINES_CONFIG.get(mines_count, MINES_GRID_SIZE)
            if not (0 <= cell < grid_size):
                return 400, {"error": "Некоректна клітинка."}

            mines = [int(x) for x in mines_str.split(",") if x.strip().isdigit()]
            opened = [int(x) for x in opened_str.split(",") if x.strip().isdigit()]

            if cell in opened:
                return 400, {"error": "Ця клітинка вже відкрита."}

            if cell in mines:
                cur.execute("UPDATE mines_games SET status = 'lost' WHERE user_id = %s", (user_id,))
                conn.commit()
                return 200, {
                    "hit_mine": True,
                    "cell": cell,
                    "mines": mines,
                    "opened": opened,
                    "status": "lost",
                }

            opened.append(cell)
            new_opened_str = ",".join(map(str, opened))
            mult = calc_mines_multiplier(mines_count, len(opened))
            payout = calc_mines_payout(int(bet), mult)
            total_safe = grid_size - mines_count

            if len(opened) >= total_safe:
                cur.execute(
                    "UPDATE mines_games SET opened_cells = %s, status = 'cashed_out' WHERE user_id = %s",
                    (new_opened_str, user_id),
                )
                conn.commit()
                new_bal = update_balance_and_bank(user_id, user_delta=payout, bank_lud_delta=-payout)
                return 200, {
                    "hit_mine": False,
                    "cell": cell,
                    "opened": opened,
                    "multiplier": mult,
                    "payout": payout,
                    "mines": mines,
                    "balance": new_bal,
                    "status": "won_all",
                }

            cur.execute(
                "UPDATE mines_games SET opened_cells = %s WHERE user_id = %s",
                (new_opened_str, user_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    return 200, {
        "hit_mine": False,
        "cell": cell,
        "opened": opened,
        "multiplier": mult,
        "potential_win": payout,
        "status": "active",
    }


async def api_mines_open(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    cell = int(data["cell"])
    async with _db_lock:
        status, payload = await asyncio.to_thread(_mines_open_sync, user_id, cell)
    return web.json_response(payload, status=status, headers=cors_headers())


def _mines_cashout_sync(user_id: int) -> tuple[int, dict]:
    conn = get_conn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT bet, mines_count, mines_positions, opened_cells, status FROM mines_games WHERE user_id = %s",
                (user_id,),
            )
            row = cur.fetchone()
            if not row or row[4] != "active":
                return 400, {"error": "Немає активної гри."}

            bet, mines_count, mines_str, opened_str, _ = row
            mines = [int(x) for x in mines_str.split(",") if x.strip().isdigit()]
            opened = [int(x) for x in opened_str.split(",") if x.strip().isdigit()]

            if len(opened) == 0:
                return 400, {"error": "Відкрийте хоча б 1 клітинку!"}

            mult = calc_mines_multiplier(mines_count, len(opened))
            payout = calc_mines_payout(int(bet), mult)
            cur.execute("UPDATE mines_games SET status = 'cashed_out' WHERE user_id = %s", (user_id,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    new_bal = update_balance_and_bank(user_id, user_delta=payout, bank_lud_delta=-payout)
    return 200, {
        "status": "cashed_out",
        "multiplier": mult,
        "payout": payout,
        "mines": mines,
        "balance": new_bal,
    }


async def api_mines_cashout(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    async with _db_lock:
        status, payload = await asyncio.to_thread(_mines_cashout_sync, user_id)
    return web.json_response(payload, status=status, headers=cors_headers())


# === API СЛІПИЙ ТОРГ (BLIND TRADE) ===
async def api_blind_start(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    bet = int(data["bet"])
    if not (BLIND_MIN_BET <= bet <= BLIND_MAX_BET):
        return web.json_response(
            {"error": f"Ставка від {BLIND_MIN_BET} до {BLIND_MAX_BET} LUD"},
            status=400,
            headers=cors_headers(),
        )

    async with _db_lock:
        bal, _ = await asyncio.to_thread(ensure_user, user_id)
        if bal < bet:
            return web.json_response({"error": "Недостатньо LUD", "balance": bal}, status=400, headers=cors_headers())

        cards, offer, hint = _generate_blind_pack(bet)

        def _save() -> bool:
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute("SELECT status FROM blind_trades WHERE user_id = %s", (user_id,))
                    row = cur.fetchone()
                    if row and row[0] == "active":
                        return False
                    cur.execute(
                        """
                        INSERT INTO blind_trades (user_id, bet, cards_json, offer, hint, status)
                        VALUES (%s, %s, %s, %s, %s, 'active')
                        ON CONFLICT (user_id) DO UPDATE SET
                            bet = EXCLUDED.bet, cards_json = EXCLUDED.cards_json,
                            offer = EXCLUDED.offer, hint = EXCLUDED.hint, status = 'active'
                        """,
                        (user_id, bet, json.dumps(cards, ensure_ascii=False), offer, hint),
                    )
                conn.commit()
                return True
            except Exception:
                conn.rollback()
                raise

        ok = await asyncio.to_thread(_save)
        if not ok:
            return web.json_response({"error": "У вас уже є активний торг"}, status=400, headers=cors_headers())

        new_bal = await asyncio.to_thread(update_balance_and_bank, user_id, -bet, bet)

    return web.json_response({"balance": new_bal, "bet": bet, "offer": offer, "hint": hint}, headers=cors_headers())


async def api_blind_resolve(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    choice = str(data.get("choice", "open"))
    if choice not in ("offer", "open"):
        return web.json_response({"error": "Некоректний вибір"}, status=400, headers=cors_headers())

    async with _db_lock:
        def _load_and_close():
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        "SELECT bet, cards_json, offer, status FROM blind_trades WHERE user_id = %s",
                        (user_id,),
                    )
                    row = cur.fetchone()
                    if not row or row[3] != "active":
                        return None
                    bet, cards_json, offer, _ = row
                    cur.execute("UPDATE blind_trades SET status = 'resolved' WHERE user_id = %s", (user_id,))
                conn.commit()
                return int(bet), json.loads(cards_json), int(offer)
            except Exception:
                conn.rollback()
                raise

        loaded = await asyncio.to_thread(_load_and_close)
        if not loaded:
            return web.json_response({"error": "Немає активного торгу"}, status=400, headers=cors_headers())

        bet, cards, offer = loaded
        cards_sum = sum(int(c["amount"]) for c in cards)
        payout = offer if choice == "offer" else cards_sum
        new_bal = await asyncio.to_thread(update_balance_and_bank, user_id, payout, -payout)

    return web.json_response(
        {
            "choice": choice,
            "payout": payout,
            "offer": offer,
            "cards_sum": cards_sum,
            "cards": cards,
            "balance": new_bal,
        },
        headers=cors_headers(),
    )


async def api_withdraw(request: web.Request) -> web.Response:
    data = await request.json()
    user_id = int(data["user_id"])
    username = data.get("username", "")
    lud_amount = int(data["lud_amount"])

    if lud_amount not in WITHDRAW_OPTIONS:
        return web.json_response({"error": "Оберіть доступний номінал виводу"}, status=400, headers=cors_headers())

    stars_amount = WITHDRAW_OPTIONS[lud_amount]
    async with _db_lock:
        current_bal, _ = await asyncio.to_thread(ensure_user, user_id, username)
        if current_bal < lud_amount:
            return web.json_response({"error": "Недостатньо LUD на балансі"}, status=400, headers=cors_headers())

        def _check_paid() -> int:
            conn = get_conn()
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM star_payments WHERE user_id = %s", (user_id,))
                row = cur.fetchone()
                return int(row[0]) if row else 0

        paid_count = await asyncio.to_thread(_check_paid)
        if paid_count == 0:
            return web.json_response(
                {"error": "Вивід доступний після хоча б одного поповнення Stars!"},
                status=400,
                headers=cors_headers(),
            )

        new_bal = await asyncio.to_thread(update_balance_and_bank, user_id, -lud_amount)

        def _insert_wd() -> int:
            conn = get_conn()
            try:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO withdrawals (user_id, username, lud_amount, stars_amount)
                        VALUES (%s, %s, %s, %s)
                        RETURNING id
                        """,
                        (user_id, username, lud_amount, stars_amount),
                    )
                    wd_id = cur.fetchone()[0]
                conn.commit()
                return int(wd_id)
            except Exception:
                conn.rollback()
                raise

        wd_id = await asyncio.to_thread(_insert_wd)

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
        f"💎 Сума: <b>{lud_amount} LUD</b> → <b>{stars_amount} ⭐</b> (Gift)",
        reply_markup=kb,
    )

    return web.json_response({"balance": new_bal, "wd_id": wd_id}, headers=cors_headers())


async def main() -> None:
    global BOT_USERNAME
    init_db()

    app = web.Application()
    app.router.add_route("OPTIONS", "/{tail:.*}", handle_options)
    app.router.add_get("/", api_index)
    app.router.add_post("/api/user", api_user)
    app.router.add_post("/api/claim_channel_task", api_claim_channel_task)
    app.router.add_post("/api/claim_invite_task", api_claim_invite_task)
    app.router.add_post("/api/create_invoice", api_create_invoice)
    app.router.add_post("/api/spin", api_spin_result)
    app.router.add_post("/api/upgrade", api_upgrade)
    app.router.add_post("/api/mines/state", api_mines_state)
    app.router.add_post("/api/mines/start", api_mines_start)
    app.router.add_post("/api/mines/open", api_mines_open)
    app.router.add_post("/api/mines/cashout", api_mines_cashout)
    app.router.add_post("/api/blind/start", api_blind_start)
    app.router.add_post("/api/blind/resolve", api_blind_resolve)
    app.router.add_post("/api/withdraw", api_withdraw)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", PORT)
    await site.start()
    logger.info(f"Веб-сервер запущено на порту {PORT}")

    try:
        me = await bot.get_me()
        if me.username:
            BOT_USERNAME = me.username
        await bot.delete_webhook(drop_pending_updates=True)
        await bot.set_my_commands([BotCommand(command="start", description="Запустити бота")])
        await dp.start_polling(bot, handle_signals=True)
    finally:
        await runner.cleanup()
        await bot.session.close()
        if _db_conn is not None and not _db_conn.closed:
            _db_conn.close()


if __name__ == "__main__":
    asyncio.run(main())