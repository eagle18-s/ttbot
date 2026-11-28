import os
import time
import tempfile
import shutil
import threading
import logging
import asyncio
import json
import re
from datetime import datetime, timedelta
from functools import wraps
from collections import defaultdict

from flask import Flask
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, MessageHandler, CallbackQueryHandler,
    filters, ContextTypes
)
from telegram.constants import ChatAction, ParseMode
from telegram.request import HTTPXRequest
import yt_dlp
import requests
from dotenv import load_dotenv

load_dotenv()

# ================== KONFİQURASİYA ==================
BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID")
KEEP_ALIVE_URL = os.getenv("KEEP_ALIVE_URL", "https://ttbot-vw3o.onrender.com/")
PING_INTERVAL = 240

MAX_FILE_SIZE_MB = 49.5
RATE_LIMIT_SECONDS = 10
MAX_CONCURRENT_DOWNLOADS = 3

ALLOWED_DOMAINS = (
    "tiktok.com", "www.tiktok.com", "vm.tiktok.com", "vt.tiktok.com",
    "instagram.com", "www.instagram.com", "instagr.am",
)

if not BOT_TOKEN:
    raise ValueError("BOT_TOKEN environment variable yoxdur!")

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# ================== QLOBAL VƏZİYYƏT ==================
_user_last_request = defaultdict(float)
_download_semaphore = asyncio.Semaphore(MAX_CONCURRENT_DOWNLOADS)
_stats = {"total_downloads": 0, "total_failures": 0, "start_time": datetime.now()}

# ================== FLASK ==================
app = Flask(__name__)

@app.route("/")
def health():
    return "Bot aktivdir ✅", 200

@app.route("/ping")
def ping():
    return "pong", 200

@app.route("/stats")
def stats_route():
    uptime = datetime.now() - _stats["start_time"]
    return {
        "uptime_seconds": int(uptime.total_seconds()),
        "total_downloads": _stats["total_downloads"],
        "total_failures": _stats["total_failures"],
    }, 200

# ================== KEEP-ALIVE ==================
def keep_alive_loop():
    """Render-in yatmasının qarşısını almaq üçün sadə ping."""
    while True:
        try:
            requests.get(KEEP_ALIVE_URL, timeout=12)
        except Exception as e:
            logger.warning(f"Keep-alive xətası: {e}")
        time.sleep(PING_INTERVAL)

# ================== KÖMƏKÇİ FUNKSİYALAR ==================
def is_allowed_domain(url: str) -> bool:
    try:
        from urllib.parse import urlparse
        host = urlparse(url).hostname.lower()
        return any(host == d or host.endswith("." + d) for d in ALLOWED_DOMAINS)
    except Exception:
        return False

def check_rate_limit(user_id: int) -> tuple[bool, int]:
    now = time.time()
    last = _user_last_request[user_id]
    elapsed = now - last
    if elapsed < RATE_LIMIT_SECONDS:
        return False, int(RATE_LIMIT_SECONDS - elapsed) + 1
    _user_last_request[user_id] = now
    return True, 0

def rate_limit_decorator(func):
    @wraps(func)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        if update.effective_user:
            allowed, remaining = check_rate_limit(update.effective_user.id)
            if not allowed:
                await update.message.reply_text(
                    f"⏳ Çox tez göndərirsiniz. {remaining} saniyə gözləyin."
                )
                return
        return await func(update, context)
    return wrapper

# ================== VIDEO YÜKLƏMƏ ==================
def download_video(url: str) -> str | None:
    ydl_opts = {
        "format": "best[height<=720][ext=mp4]/best[ext=mp4]/bestvideo[ext=mp4]+bestaudio/best",
        "outtmpl": os.path.join(tempfile.mkdtemp(prefix="tgdl_"), "%(id)s.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 4,
        "fragment_retries": 4,
        "socket_timeout": 30,
        "max_filesize": int(MAX_FILE_SIZE_MB * 1024 * 1024),
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Referer": "https://www.tiktok.com/",
        },
    }

    tmp_dir = None
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)

            if not info:
                return None

            if info.get("_type") == "playlist":
                return None

            filename = ydl.prepare_filename(info)

            if not os.path.exists(filename):
                base_dir = os.path.dirname(filename)
                for f in os.listdir(base_dir):
                    if str(info.get("id")) in f and f.endswith((".mp4", ".webm", ".mkv")):
                        filename = os.path.join(base_dir, f)
                        break

            if os.path.exists(filename) and os.path.getsize(filename) > 10000:
                tmp_dir = os.path.dirname(filename)
                return filename

            return None

    except Exception as e:
        logger.error(f"Download xətası [{url}]: {e}")
        return None
    finally:
        if tmp_dir is None:
            pass

# ================== HANDLERS ==================
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    logger.error("Exception:", exc_info=context.error)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    keyboard = [
        [InlineKeyboardButton("📖 Kömək", callback_data="help"),
         InlineKeyboardButton("📊 Statistika", callback_data="stats")],
    ]
    await update.message.reply_text(
        "🎬 **Salam!**\n\n"
        "Mənə TikTok və ya Instagram linki at.\n"
        "Mən sənə **su nişansız** video göndərəcəyəm.\n\n"
        "**Əmrlər:**\n"
        "/start — Bu mesaj\n"
        "/help — Ətraflı kömək\n"
        "/stats — Bot statistikası\n"
        "/ping — Botun işlək olduğunu yoxla\n\n"
        "Sadəcə linki göndər 👇",
        reply_markup=InlineKeyboardMarkup(keyboard),
        parse_mode=ParseMode.MARKDOWN,
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 **Kömək**\n\n"
        "**Dəstəklənən platformalar:**\n"
        "• TikTok (su nişansız)\n"
        "• Instagram Reels / Posts\n\n"
        "**Limitlər:**\n"
        f"• Maksimum fayl ölçüsü: {MAX_FILE_SIZE_MB} MB\n"
        f"• Rate limit: hər {RATE_LIMIT_SECONDS} saniyədə 1 video\n"
        f"• Eyni vaxtda maksimum {MAX_CONCURRENT_DOWNLOADS} yükləmə",
        parse_mode=ParseMode.MARKDOWN,
    )

async def stats_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uptime = datetime.now() - _stats["start_time"]
    hours, remainder = divmod(int(uptime.total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)
    await update.message.reply_text(
        f"📊 **Bot Statistikası**\n\n"
        f"⏱ İşləmə müddəti: {hours}s {minutes}d {seconds}san\n"
        f"✅ Uğurlu yükləmələr: {_stats['total_downloads']}\n"
        f"❌ Uğursuz cəhdlər: {_stats['total_failures']}",
        parse_mode=ParseMode.MARKDOWN,
    )

async def ping_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    start_t = time.time()
    msg = await update.message.reply_text("🏓 Pong!")
    latency = int((time.time() - start_t) * 1000)
    await msg.edit_text(f"🏓 Pong! `{latency}ms`", parse_mode=ParseMode.MARKDOWN)

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.data == "help":
        await query.message.reply_text("📖 Kömək üçün /help yazın və ya link göndərin.")
    elif query.data == "stats":
        await query.message.reply_text(
            f"📊 Uğurlu: {_stats['total_downloads']} | Uğursuz: {_stats['total_failures']}"
        )

@rate_limit_decorator
async def handle_link(update: Update, context: ContextTypes.DEFAULT_TYPE):
    url = update.message.text.strip()

    if not is_allowed_domain(url):
        await update.message.reply_text(
            "❌ Yalnız **TikTok** və **Instagram** linkləri qəbul edilir.",
            parse_mode=ParseMode.MARKDOWN,
        )
        return

    status_msg = await update.message.reply_text("⏳ Növbəyə alındı...")
    await update.message.chat.send_action(ChatAction.UPLOAD_VIDEO)

    file_path = None
    tmp_dir = None

    async with _download_semaphore:
        try:
            await status_msg.edit_text("⏳ Video yüklənir...")
            loop = asyncio.get_running_loop()
            file_path = await loop.run_in_executor(None, download_video, url)

            if not file_path or not os.path.exists(file_path):
                _stats["total_failures"] += 1
                await status_msg.edit_text("❌ Video yüklənə bilmədi.")
                return

            tmp_dir = os.path.dirname(file_path)
            size_mb = os.path.getsize(file_path) / (1024 * 1024)

            if size_mb > MAX_FILE_SIZE_MB:
                await status_msg.edit_text(f"⚠️ Video çox böyükdür ({size_mb:.1f} MB).")
                return

            await status_msg.edit_text("📤 Telegram-a göndərilir...")

            with open(file_path, "rb") as video_file:
                await update.message.reply_video(
                    video=video_file,
                    caption="✅ Su nişansız video hazırdır!",
                    supports_streaming=True,
                )

            _stats["total_downloads"] += 1
            await status_msg.delete()

        except Exception as e:
            _stats["total_failures"] += 1
            logger.error(f"Handler xətası: {e}", exc_info=True)
            try:
                await status_msg.edit_text("❌ Xəta baş verdi.")
            except:
                pass
        finally:
            if tmp_dir and os.path.exists(tmp_dir):
                shutil.rmtree(tmp_dir, ignore_errors=True)
            elif file_path and os.path.exists(file_path):
                try: os.remove(file_path)
                except: pass

# ================== START ==================
def main():
    # 🔴 PYTHON 3.14 XƏTASININ HƏLLİ (Event Loop)
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)

    request = HTTPXRequest(
        connection_pool_size=8,
        connect_timeout=20.0,
        read_timeout=60.0,
        write_timeout=60.0,
        media_write_timeout=120.0,
    )

    application = (
        Application.builder()
        .token(BOT_TOKEN)
        .request(request)
        .build()
    )

    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("help", help_command))
    application.add_handler(CommandHandler("stats", stats_command))
    application.add_handler(CommandHandler("ping", ping_command))
    application.add_handler(CallbackQueryHandler(button_callback))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_link))
    application.add_error_handler(error_handler)

    ka_thread = threading.Thread(target=keep_alive_loop, daemon=True)
    ka_thread.start()

    port = int(os.environ.get("PORT", 10000))
    flask_thread = threading.Thread(
        target=lambda: app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False),
        daemon=True,
    )
    flask_thread.start()

    logger.info("Bot polling başladı...")
    application.run_polling(
        allowed_updates=Update.ALL_TYPES,
        drop_pending_updates=True,
    )

if __name__ == "__main__":
    main()
