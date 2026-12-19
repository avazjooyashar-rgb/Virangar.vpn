# ============================================================
# keyboards.py  [نسخه‌ی اصلاح‌شده]
# کیبوردهای Reply و Inline مشترک
#
# تغییرات:
#   - کیبورد ثابت (is_persistent): وقتی کیبورد گوشی بسته میشه، منوی
#     ربات همیشه پایین می‌مونه و جمع نمیشه
#   - دکمه‌های رنگی (Bot API 9.4): فقط دکمه‌ی خرید (کیبورد کاربر)
#   - کیبوردهای کاربر و ادمین جمع‌وجور شدن
#   - راهنما برگشت و «پنل نمایندگی» تمام‌عرض بالای سوپر ادمین اومد
#   - ایموجی‌های کیبورد کاربر عوض شد (متن دکمه‌ها باید توی هندلرها و
#     MENU_SHORTCUTS هم همین باشه)
#   - اگه نسخه‌ی کتابخونه یا تلگرام کاربر از رنگ/ثابت‌بودن پشتیبانی
#     نکنه، بدون خطا همون کیبورد ساده نشون داده میشه
# ============================================================

from telebot import types

from database import get_setting


# رنگ دکمه‌ها
GREEN = "success"
BLUE = "primary"
RED = "danger"

PLACEHOLDER = "یکی از گزینه‌ها رو انتخاب کن 👇"


# ============================================================
# HELPERS (با fallback امن برای نسخه‌های قدیمی‌تر کتابخونه)
# ============================================================

def _btn(text, style=None):
    """دکمه‌ی کیبورد پایین؛ اگه کتابخونه style رو نشناخت، دکمه‌ی ساده."""
    if style:
        try:
            return types.KeyboardButton(text, style=style)
        except TypeError:
            pass
    return types.KeyboardButton(text)


def _ibtn(text, style=None, **kwargs):
    """دکمه‌ی شیشه‌ای؛ اگه کتابخونه style رو نشناخت، دکمه‌ی ساده."""
    if style:
        try:
            return types.InlineKeyboardButton(text, style=style, **kwargs)
        except TypeError:
            pass
    return types.InlineKeyboardButton(text, **kwargs)


def _reply_markup():
    """کیبورد ثابت و جمع‌نشدنی؛ با fallback اگه پارامترها پشتیبانی نشن."""
    attempts = (
        dict(resize_keyboard=True, one_time_keyboard=False,
             is_persistent=True, input_field_placeholder=PLACEHOLDER),
        dict(resize_keyboard=True, one_time_keyboard=False,
             input_field_placeholder=PLACEHOLDER),
        dict(resize_keyboard=True),
    )
    for kwargs in attempts:
        try:
            return types.ReplyKeyboardMarkup(**kwargs)
        except TypeError:
            continue
    return types.ReplyKeyboardMarkup()


# ============================================================
# USER KEYBOARD
# ============================================================

def user_keyboard(is_super_admin=False):
    kb = _reply_markup()

    kb.row(_btn("🛒 خرید VPN", GREEN))
    kb.row(_btn("🎁 تست رایگان"), _btn("🔐 سرویس‌های من"))
    kb.row(_btn("👛 کیف پول"), _btn("🎉 دعوت دوستان"), _btn("👤 حساب کاربری"))
    kb.row(_btn("📖 راهنما"), _btn("🎧 پشتیبانی"))
    kb.row(_btn("💼 پنل نمایندگی"))

    if is_super_admin:
        kb.row(_btn("👑 پنل سوپر ادمین", RED))

    return kb


# ============================================================
# ADMIN KEYBOARD (جمع‌وجور و بدون رنگ)
# ============================================================

def admin_keyboard():
    kb = _reply_markup()

    kb.row(_btn("📊 داشبورد"))
    kb.row(_btn("👥 کاربران"), _btn("📦 سرویس‌ها"))
    kb.row(_btn("🖥 مدیریت پنل‌ها"), _btn("💎 مدیریت پلن‌های VPN"))
    kb.row(_btn("💰 پرداخت‌ها"), _btn("💳 تنظیمات پرداخت"), _btn("📈 گزارش‌ها"))
    kb.row(_btn("🤝 مدیریت نمایندگان"), _btn("🎁 مدیریت تست رایگان"))
    kb.row(_btn("📢 ارسال همگانی"), _btn("📢 عضویت اجباری"), _btn("🧩 منوی کاربر"))
    kb.row(_btn("🎫 مدیریت تیکت‌ها"), _btn("👑 مدیران"), _btn("🛡 امنیت"))
    kb.row(_btn("💾 Backup / Restore"), _btn("🔧 وضعیت سیستم"), _btn("⚙️ تنظیمات"))
    kb.row(_btn("🏠 منوی کاربر"))

    return kb


# ============================================================
# FORCE JOIN (inline)
# ============================================================

def force_join_markup():
    markup = types.InlineKeyboardMarkup()

    url = get_setting("force_join_url", "").strip()

    # متن دکمه‌ی عضویت، قابل تنظیم توسط ادمین از پنل (پیش‌فرض اگر خالی بود)
    btn_text = get_setting("force_join_button_text", "").strip()
    if not btn_text:
        btn_text = "📢 عضویت در کانال"

    if url:
        markup.add(_ibtn(btn_text, BLUE, url=url))

    markup.add(_ibtn("✅ بررسی عضویت", GREEN, callback_data="check_join"))

    return markup
