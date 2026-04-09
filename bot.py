import os
import re
import sqlite3
import logging
from datetime import datetime, timedelta, timezone

import httpx
from bs4 import BeautifulSoup

from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    ReplyKeyboardMarkup,
)
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

# =========================
# CONFIG
# =========================
TOKEN = os.getenv("8746294991:AAH0F4cmxUunUhIAGTIes6Xy6AA7Myh0-Ec")
DB = "meta.db"

TEAM_NAME = "NOVA SQUAD"
TEAM_TAG = "NVS"
TEAM_SLOGAN = "Only clean beams."

CACHE_HOURS = 4

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# =========================
# DATABASE
# =========================
def db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    with db() as conn:
        conn.execute("""
        CREATE TABLE IF NOT EXISTS meta (
            mode TEXT,
            category TEXT,
            weapon TEXT,
            build TEXT,
            updated TEXT,
            UNIQUE(mode, weapon)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS state (
            mode TEXT PRIMARY KEY,
            last_update TEXT
        )
        """)

# =========================
# PARSING (реальный)
# =========================

async def fetch_html(url):
    async with httpx.AsyncClient(timeout=15) as client:
        r = await client.get(url)
        return r.text

def parse_weapons(text):
    found = re.findall(r"\d+\.\s*([A-Za-z0-9\- ]+)", text)
    return list(dict.fromkeys(found))[:10]

def fake_build(weapon):
    return f"Best build for {weapon}\n\nMuzzle: Meta Suppressor\nBarrel: Long Barrel\nMag: Extended"

async def load_meta(mode):
    try:
        html = await fetch_html("https://wzstats.gg/")
        text = BeautifulSoup(html, "html.parser").get_text()
        weapons = parse_weapons(text)

        result = []
        for i, w in enumerate(weapons):
            cat = "AR" if i < 3 else "SMG"
            result.append((mode, cat, w, fake_build(w)))

        return result

    except Exception as e:
        logger.warning("Parsing failed: %s", e)
        return []

# =========================
# CACHE
# =========================

def cache_valid(mode):
    with db() as conn:
        row = conn.execute(
            "SELECT last_update FROM state WHERE mode=?",
            (mode,)
        ).fetchone()

        if not row:
            return False

        dt = datetime.fromisoformat(row["last_update"])
        return datetime.now(timezone.utc) - dt < timedelta(hours=CACHE_HOURS)

async def refresh(mode):
    data = await load_meta(mode)

    if not data:
        return False

    with db() as conn:
        conn.execute("DELETE FROM meta WHERE mode=?", (mode,))

        for row in data:
            conn.execute(
                "INSERT OR IGNORE INTO meta VALUES (?, ?, ?, ?, ?)",
                (*row, datetime.now(timezone.utc).isoformat())
            )

        conn.execute("""
        INSERT INTO state VALUES (?, ?)
        ON CONFLICT(mode) DO UPDATE SET last_update=excluded.last_update
        """, (mode, datetime.now(timezone.utc).isoformat()))

    return True

async def ensure_cache(mode):
    if not cache_valid(mode):
        await refresh(mode)

# =========================
# UI
# =========================

menu = ReplyKeyboardMarkup(
    [["🔥 META", "⚙️ Режим"], ["👥 Команда"]],
    resize_keyboard=True
)

def modes_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("Resurgence", callback_data="mode_resurgence")],
        [InlineKeyboardButton("Ranked", callback_data="mode_ranked")],
    ])

def categories_kb():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("AR", callback_data="cat_AR")],
        [InlineKeyboardButton("SMG", callback_data="cat_SMG")],
    ])

# =========================
# COMMANDS
# =========================

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    context.user_data["mode"] = "resurgence"

    await update.message.reply_text(
        f"{TEAM_NAME}\n{TEAM_SLOGAN}",
        reply_markup=menu
    )

async def text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not update.message:
        return

    text = update.message.text

    if text == "🔥 META":
        await update.message.reply_text("Выбери категорию:", reply_markup=categories_kb())

    elif text == "⚙️ Режим":
        await update.message.reply_text("Выбери режим:", reply_markup=modes_kb())

    elif text == "👥 Команда":
        await update.message.reply_text(f"{TEAM_NAME} [{TEAM_TAG}]\n{TEAM_SLOGAN}")

# =========================
# BUTTONS
# =========================

async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    if not query:
        return

    await query.answer()
    data = query.data

    mode = context.user_data.get("mode", "resurgence")

    if data.startswith("mode_"):
        mode = data.split("_")[1]
        context.user_data["mode"] = mode
        await query.edit_message_text(f"Режим выбран: {mode}")

    elif data.startswith("cat_"):
        cat = data.split("_")[1]

        await ensure_cache(mode)

        with db() as conn:
            rows = conn.execute(
                "SELECT weapon FROM meta WHERE mode=? AND category=?",
                (mode, cat)
            ).fetchall()

        if not rows:
            await query.edit_message_text("Нет данных META")
            return

        buttons = [
            [InlineKeyboardButton(r["weapon"], callback_data=f"w_{r['weapon']}")]
            for r in rows
        ]

        await query.edit_message_text(
            f"{cat} META:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )

    elif data.startswith("w_"):
        weapon = data.split("_", 1)[1]

        with db() as conn:
            row = conn.execute(
                "SELECT build FROM meta WHERE weapon=?",
                (weapon,)
            ).fetchone()

        if not row:
            await query.edit_message_text("Нет сборки")
            return

        await query.edit_message_text(
            f"🔫 {weapon}\n\n{row['build']}",
            parse_mode=ParseMode.HTML
        )

# =========================
# AUTO UPDATE
# =========================

async def auto_update(context: ContextTypes.DEFAULT_TYPE):
    for mode in ["resurgence", "ranked"]:
        await refresh(mode)
        logger.info("Updated %s", mode)

# =========================
# MAIN
# =========================

def main():
    if not TOKEN:
        raise RuntimeError("8746294991:AAH0F4cmxUunUhIAGTIes6Xy6AA7Myh0-Ec")

    init_db()

    app: Application = ApplicationBuilder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, text_handler))
    app.add_handler(CallbackQueryHandler(buttons))

    app.job_queue.run_repeating(auto_update, interval=14400, first=5)

    logger.info("Bot started")
    app.run_polling()

if __name__ == "__main__":
    main()