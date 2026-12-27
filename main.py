
import os
import sqlite3
import random
from datetime import datetime, timedelta, timezone

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    ContextTypes
)

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
CHANNEL = os.getenv("REQUIRED_CHANNEL", "")

db = sqlite3.connect("giveaways.db", check_same_thread=False)
db.execute("""
CREATE TABLE IF NOT EXISTS giveaways (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER,
    prize TEXT,
    ends TEXT,
    active INTEGER DEFAULT 1
)
""")
db.execute("""
CREATE TABLE IF NOT EXISTS participants (
    giveaway_id INTEGER,
    user_id INTEGER,
    username TEXT,
    UNIQUE(giveaway_id, user_id)
)
""")
db.commit()


def is_admin(user_id):
    return user_id == ADMIN_ID and ADMIN_ID != 0


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎉 Добро пожаловать в KisnyGiveawayBot!\n\n"
        "Участвуй в розыгрышах и выигрывай призы!\n"
        "Команда участия: /join"
    )


async def new_giveaway(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    if len(context.args) < 3:
        await update.message.reply_text(
            "Формат: /new 24 1 Победитель получит приз"
        )
        return

    try:
        hours = int(context.args[0])
        winners = int(context.args[1])
        prize = " ".join(context.args[2:])

        if hours < 1 or winners < 1:
            raise ValueError

    except ValueError:
        await update.message.reply_text("Проверь количество часов и победителей.")
        return

    end = datetime.now(timezone.utc) + timedelta(hours=hours)

    cursor = db.execute(
        "INSERT INTO giveaways (chat_id, prize, ends) VALUES (?, ?, ?)",
        (update.effective_chat.id, f"{winners}|{prize}", end.isoformat())
    )
    giveaway_id = cursor.lastrowid
    db.commit()

    keyboard = InlineKeyboardMarkup([[
        InlineKeyboardButton(
            "🎉 Участвовать",
            callback_data=f"join_{giveaway_id}"
        )
    ]])

    await update.message.reply_text(
        f"🎁 РОЗЫГРЫШ!\n\n"
        f"Приз: {prize}\n"
        f"Количество победителей: {winners}\n"
        f"Завершение: {end.strftime('%d.%m.%Y %H:%M UTC')}\n\n"
        f"Нажимай кнопку и участвуй!",
        reply_markup=keyboard
    )

    context.job_queue.run_once(
        finish_giveaway,
        hours * 3600,
        data=giveaway_id,
        name=f"giveaway_{giveaway_id}"
    )


async def join(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    giveaway_id = int(query.data.split("_")[1])

    giveaway = db.execute(
        "SELECT active FROM giveaways WHERE id=?",
        (giveaway_id,)
    ).fetchone()

    if not giveaway or not giveaway[0]:
        await query.message.reply_text("Розыгрыш уже завершён.")
        return

    user = query.from_user

    if CHANNEL:
        try:
            member = await context.bot.get_chat_member(
                CHANNEL, user.id
            )
            if member.status in ("left", "kicked"):
                await query.answer(
                    "Сначала подпишись на канал!",
                    show_alert=True
                )
                return
        except Exception:
            await query.answer(
                "Не удалось проверить подписку. Попробуй позже.",
                show_alert=True
            )
            return

    try:
        db.execute(
            "INSERT INTO participants VALUES (?, ?, ?)",
            (giveaway_id, user.id, user.username or user.first_name)
        )
        db.commit()
        await query.answer("Ты участвуешь! Удачи 🎉", show_alert=True)
    except sqlite3.IntegrityError:
        await query.answer("Ты уже участвуешь!", show_alert=True)


async def finish_giveaway(context: ContextTypes.DEFAULT_TYPE):
    giveaway_id = context.job.data

    giveaway = db.execute(
        "SELECT chat_id, prize, active FROM giveaways WHERE id=?",
        (giveaway_id,)
    ).fetchone()

    if not giveaway or not giveaway[2]:
        return

    chat_id, prize_data, _ = giveaway
    winners_count, prize = prize_data.split("|", 1)
    winners_count = int(winners_count)

    participants = db.execute(
        "SELECT user_id, username FROM participants WHERE giveaway_id=?",
        (giveaway_id,)
    ).fetchall()

    db.execute(
        "UPDATE giveaways SET active=0 WHERE id=?",
        (giveaway_id,)
    )
    db.commit()

    if not participants:
        await context.bot.send_message(
            chat_id, "😔 Розыгрыш завершён. Участников нет."
        )
        return

    winners = random.sample(
        participants, min(winners_count, len(participants))
    )

    result = "🏆 РОЗЫГРЫШ ЗАВЕРШЁН!\n\n"
    result += f"Приз: {prize}\n\nПобедители:\n"

    for i, winner in enumerate(winners, 1):
        result += f"{i}. @{winner[1]} (ID: {winner[0]})\n"

    await context.bot.send_message(chat_id, result)


async def stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    total = db.execute(
        "SELECT COUNT(*) FROM participants"
    ).fetchone()[0]

    active = db.execute(
        "SELECT COUNT(*) FROM giveaways WHERE active=1"
    ).fetchone()[0]

    await update.message.reply_text(
        f"📊 Статистика KisnyGiveawayBot\n\n"
        f"Участий: {total}\n"
        f"Активных розыгрышей: {active}"
    )


async def admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_admin(update.effective_user.id):
        return

    await update.message.reply_text(
        "⚙️ АДМИН-ПАНЕЛЬ\n\n"
        "/new 24 1 Приз — создать розыгрыш\n"
        "/stats — статистика"
    )


async def post_init(application):
    rows = db.execute(
        "SELECT id, ends FROM giveaways WHERE active=1"
    ).fetchall()

    now = datetime.now(timezone.utc)

    for giveaway_id, end_string in rows:
        end = datetime.fromisoformat(end_string)
        seconds = max(0, (end - now).total_seconds())

        application.job_queue.run_once(
            finish_giveaway,
            seconds,
            data=giveaway_id,
            name=f"giveaway_{giveaway_id}"
        )


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN не задан!")

    app = (
        Application.builder()
        .token(TOKEN)
        .post_init(post_init)
        .build()
    )

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("new", new_giveaway))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("admin", admin))
    app.add_handler(
        CallbackQueryHandler(join, pattern=r"^join_\d+$")
    )

    print("KisnyGiveawayBot started!")
    app.run_polling()


if __name__ == "__main__":
    main()
