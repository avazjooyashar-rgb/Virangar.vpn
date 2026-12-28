# ============================================================
# admin_dashboard.py
# پنل مدیریت: داشبورد، کاربران، امنیت، وضعیت سیستم، بکاپ
# ============================================================

import os
import shutil
import sqlite3
import tempfile
import time
from datetime import datetime

from telebot import types

from config import bot
from database import db_execute, now
from models import get_user, is_admin, is_superadmin
from decorators import admin_only
from keyboards import admin_keyboard


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "virangarvpn.db")
STARTED = time.time()


@bot.message_handler(commands=["admin"])
def admin_command(message):
    if not is_admin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ دسترسی ندارید.")
        return

    bot.send_message(
        message.chat.id,
        "👑 <b>پنل مدیریت VirangarVPN</b>",
        reply_markup=admin_keyboard()
    )


# ============================================================
# DASHBOARD
# ============================================================

@bot.message_handler(func=lambda m: m.text == "📊 داشبورد")
@admin_only
def admin_dashboard(message):
    users = db_execute("SELECT COUNT(*) c FROM users", fetchone=True)["c"]

    active_users = db_execute(
        "SELECT COUNT(DISTINCT user_id) c FROM services WHERE status='active'",
        fetchone=True
    )["c"]

    services = db_execute(
        "SELECT COUNT(*) c FROM services WHERE status='active'",
        fetchone=True
    )["c"]

    revenue = db_execute(
        "SELECT COALESCE(SUM(amount),0) total FROM payments WHERE status='approved'",
        fetchone=True
    )["total"]

    panels = db_execute(
        "SELECT COUNT(*) c FROM panels WHERE active=1",
        fetchone=True
    )["c"]

    bot.send_message(
        message.chat.id,
        "📊 <b>داشبورد</b>\n\n"
        f"👥 کاربران: {users}\n"
        f"🟢 کاربران فعال: {active_users}\n"
        f"📦 سرویس فعال: {services}\n"
        f"🖥 پنل فعال: {panels}\n"
        f"💰 درآمد: {revenue:,} تومان"
    )


# ============================================================
# USERS
# ============================================================

@bot.message_handler(func=lambda m: m.text == "👥 کاربران")
@admin_only
def admin_users(message):
    count = db_execute("SELECT COUNT(*) c FROM users", fetchone=True)["c"]

    bot.send_message(
        message.chat.id,
        f"👥 <b>مدیریت کاربران</b>\n\n"
        f"تعداد کاربران: {count}\n\n"
        "برای جستجو، Telegram ID کاربر را ارسال کنید."
    )

    bot.register_next_step_handler(message, admin_user_search)


def admin_user_search(message):
    try:
        tg_id = int(message.text.strip())
    except Exception:
        bot.send_message(message.chat.id, "❌ آیدی نامعتبر.")
        return

    user = get_user(tg_id)

    if not user:
        bot.send_message(message.chat.id, "❌ کاربر پیدا نشد.")
        return

    services = db_execute(
        "SELECT COUNT(*) c FROM services WHERE user_id=?",
        (user["id"],), fetchone=True
    )["c"]

    text = (
        "👤 <b>اطلاعات کاربر</b>\n\n"
        f"🆔 {user['telegram_id']}\n"
        f"👤 @{user['username'] or '---'}\n"
        f"💰 موجودی: {user['balance']:,}\n"
        f"📦 سرویس‌ها: {services}\n"
        f"🚫 مسدود: {'بله' if user['is_blocked'] else 'خیر'}"
    )

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton(
        "🚫 مسدود/رفع مسدودی", callback_data=f"blockuser:{tg_id}"
    ))

    bot.send_message(message.chat.id, text, reply_markup=kb)


@bot.callback_query_handler(func=lambda call: call.data.startswith("blockuser:"))
def block_user(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "⛔ فقط سوپر ادمین", show_alert=True)
        return

    tg_id = int(call.data.split(":")[1])
    user = get_user(tg_id)

    if not user:
        bot.answer_callback_query(call.id, "❌ کاربر پیدا نشد")
        return

    new_status = 0 if user["is_blocked"] else 1

    db_execute(
        "UPDATE users SET is_blocked=?, updated_at=? WHERE telegram_id=?",
        (new_status, now(), tg_id)
    )

    bot.answer_callback_query(
        call.id, "🚫 مسدود شد" if new_status else "✅ رفع مسدودی شد"
    )


# ============================================================
# SECURITY
# ============================================================

@bot.message_handler(func=lambda m: m.text == "🛡 امنیت")
@admin_only
def security_menu(message):
    total = db_execute(
        "SELECT COUNT(*) c FROM users WHERE is_blocked=1", fetchone=True
    )["c"]

    kb = types.InlineKeyboardMarkup()
    for i in range(min(total, 20)):
        u = db_execute(
            "SELECT telegram_id, username FROM users "
            "WHERE is_blocked=1 ORDER BY telegram_id LIMIT 1 OFFSET ?",
            (i,), fetchone=True
        )
        name = u["username"] or u["telegram_id"]
        kb.add(types.InlineKeyboardButton(
            f"✅ رفع مسدودی {name}",
            callback_data=f"blockuser:{u['telegram_id']}"
        ))

    bot.send_message(
        message.chat.id,
        f"🛡 <b>امنیت</b>\n\n🚫 کاربران مسدود: {total}",
        reply_markup=kb
    )


# ============================================================
# SYSTEM STATUS
# ============================================================

def _duration(seconds):
    d, r = divmod(int(seconds), 86400)
    h, r = divmod(r, 3600)
    return f"{d} روز، {h} ساعت، {r // 60} دقیقه"


@bot.message_handler(func=lambda m: m.text == "🔧 وضعیت سیستم")
@admin_only
def system_status(message):
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":")
            mem[key] = int(value.split()[0])
    ram = 100 - mem["MemAvailable"] * 100 / mem["MemTotal"]

    disk = shutil.disk_usage("/")
    with open("/proc/uptime") as f:
        uptime = float(f.read().split()[0])

    panels = db_execute(
        "SELECT COUNT(*) c FROM panels WHERE active=1", fetchone=True
    )["c"]
    db_mb = os.path.getsize(DB_PATH) / 1024 / 1024

    bot.send_message(
        message.chat.id,
        "🔧 <b>وضعیت سیستم</b>\n\n"
        f"🧠 رم: {ram:.0f}%\n"
        f"💽 دیسک: {disk.used * 100 / disk.total:.0f}%\n"
        f"⚙️ بار CPU: {os.getloadavg()[0]:.2f}\n"
        f"🖥 آپتایم سرور: {_duration(uptime)}\n"
        f"🤖 آپتایم ربات: {_duration(time.time() - STARTED)}\n"
        f"🗄 دیتابیس: {db_mb:.2f} MB\n"
        f"🌐 پنل فعال: {panels}\n\n"
        f"🕒 {datetime.now():%Y-%m-%d %H:%M}"
    )


# ============================================================
# BACKUP
# ============================================================

@bot.message_handler(func=lambda m: m.text == "💾 Backup / Restore")
@admin_only
def backup(message):
    if not is_superadmin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ فقط سوپر ادمین.")
        return

    name = f"backup_{datetime.now():%Y-%m-%d_%H-%M}.db"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, name)
        src = sqlite3.connect(DB_PATH)
        dst = sqlite3.connect(path)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()

        # همیشه به چت خصوصی خود سوپر ادمین فرستاده می‌شه
        with open(path, "rb") as f:
            bot.send_document(
                message.from_user.id, f,
                caption="💾 بکاپ دیتابیس. برای کسی فوروارد نکن."
            )
