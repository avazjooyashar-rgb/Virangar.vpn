# ============================================================
# main.py
# نقطه ورود اصلی ربات
# همه ماژول‌های هندلر اینجا import می‌شوند تا روی bot ثبت شوند
# ترتیب مهم است: هندلر fallback باید همیشه آخرین هندلر باشد.
# ============================================================

from config import bot, BOT_NAME, SUPER_ADMIN_ID
from core import init_db, DB_PATH, get_user, is_admin, user_keyboard, admin_keyboard

# ---------------- USER-SIDE HANDLERS ----------------
import user                     # noqa: F401  (/start، خرید، تمدید، تست، رفرال، پشتیبانی)
import payment                  # noqa: F401  (پرداخت، کیف پول، تأیید خودکار)
import reseller                 # noqa: F401  (پنل نمایندگی + کم‌کردن حجم)

# ---------------- ADMIN-SIDE HANDLERS ----------------
import admin                    # noqa: F401  (کل پنل ادمین)
# import admin_management       # noqa: F401  (مدیران، بکاپ، گزارش، امنیت، تنظیمات) — فایل وجود نداره، موقتاً غیرفعال شد

# ---------------- BACKGROUND WORKERS ----------------
from payment import start_sms_server   # تأیید خودکار کارت‌به‌کارت با پیامک بانک

# ---------------- FALLBACK (باید آخرین هندلر باشد) ----------------
@bot.message_handler(func=lambda message: True)
def fallback(message):
    if not message.text:
        return

    if message.text.startswith("/"):
        return

    user = get_user(message.from_user.id)

    if user and user["is_blocked"]:
        bot.send_message(message.chat.id, "⛔ حساب شما مسدود است.")
        return

    bot.send_message(
        message.chat.id,
        "از منوی زیر استفاده کنید.",
        reply_markup=(
            admin_keyboard()
            if is_admin(message.from_user.id)
            else user_keyboard()
        )
    )


if __name__ == "__main__":
    init_db()
    reseller.start()
    start_sms_server()   # باید بعد از init_db باشد (ستون unique_amount رو می‌سازه)

    print("=" * 50)
    print(f"{BOT_NAME} Bot is running...")
    print(f"Database: {DB_PATH}")
    print(f"Super Admin: {SUPER_ADMIN_ID}")
    print("=" * 50)

    bot.infinity_polling(
        skip_pending=True,
        allowed_updates=["message", "callback_query"]
    )
