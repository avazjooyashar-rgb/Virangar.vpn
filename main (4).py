# ============================================================
# main.py
# نقطه ورود اصلی ربات
# همه ماژول‌های هندلر اینجا import می‌شوند تا روی bot ثبت شوند
# ترتیب مهم است: fallback.py باید همیشه آخر import شود.
# ============================================================

from config import bot, BOT_NAME, SUPER_ADMIN_ID
from database import init_db, DB_PATH

# ---------------- USER-SIDE HANDLERS ----------------
import force_join          # noqa: F401  (/start, عضویت اجباری)
import handlers_shop        # noqa: F401  (خرید VPN، سرویس‌های من)
import handlers_renewal     # noqa: F401  (تمدید سرویس، افزایش حجم)
import payment                  # noqa: F401  (پرداخت، کیف پول، تأیید خودکار)
import handlers_trial       # noqa: F401  (تست رایگان)
import reseller                 # noqa: F401  (پنل نمایندگی + کم‌کردن حجم)
import handlers_license     # noqa: F401  (لایسنس ربات)
import handlers_support     # noqa: F401  (پشتیبانی، تیکت)
import handlers_misc        # noqa: F401  (راهنما، حساب کاربری)

# ---------------- ADMIN-SIDE HANDLERS ----------------
import admin                    # noqa: F401  (کل پنل ادمین)
# import admin_management       # noqa: F401  (مدیران، بکاپ، گزارش، امنیت، تنظیمات) — فایل وجود نداره، موقتاً غیرفعال شد

# ---------------- BACKGROUND WORKERS ----------------
from payment import start_sms_server   # تأیید خودکار کارت‌به‌کارت با پیامک بانک

# ---------------- FALLBACK (باید آخرین import باشد) ----------------
import fallback                 # noqa: F401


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
