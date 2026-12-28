# ============================================================
# keyboards.py
# کیبوردهای Reply و Inline مشترک
# ============================================================

from telebot import types

from database import get_setting


# رنگ دکمه‌ها
GREEN = "success"
BLUE = "primary"
RED = "danger"

PLACEHOLDER = "یکی از گزینه‌ها رو انتخاب کن 👇"


# ============================================================
# HELPERS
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
    """کیبورد ثابت؛ با fallback اگه پارامترها پشتیبانی نشن."""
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
# ADMIN KEYBOARD
# ============================================================

def admin_keyboard():
    kb = _reply_markup()

    # آمار
    kb.row(_btn("📊 داشبورد"))

    # کاربران و پشتیبانی
    kb.row(_btn("👥 کاربران"), _btn("🎫 مدیریت تیکت‌ها"))

    # فروش
    kb.row(_btn("🖥 مدیریت پنل‌ها"), _btn("💎 مدیریت پلن‌های VPN"))
    kb.row(_btn("💰 پرداخت‌ها"), _btn("💳 تنظیمات پرداخت"))
    kb.row(_btn("🤝 مدیریت نمایندگان"), _btn("🎁 مدیریت تست رایگان"))

    # اطلاع‌رسانی
    kb.row(_btn("📢 ارسال همگانی"), _btn("📢 عضویت اجباری"))

    # سیستم
    kb.row(_btn("⚙️ تنظیمات"), _btn("🛡 امنیت"))
    kb.row(_btn("💾 Backup / Restore"), _btn("🔧 وضعیت سیستم"))

    # برگشت
    kb.row(_btn("🏠 منوی کاربر"))

    return kb


# ============================================================
# FORCE JOIN (inline)
# ============================================================

def force_join_markup():
    markup = types.InlineKeyboardMarkup()

    url = get_setting("force_join_url", "").strip()

    btn_text = get_setting("force_join_button_text", "").strip()
    if not btn_text:
        btn_text = "📢 عضویت در کانال"

    if url:
        markup.add(_ibtn(btn_text, BLUE, url=url))

    markup.add(_ibtn("✅ بررسی عضویت", GREEN, callback_data="check_join"))

    return markup
