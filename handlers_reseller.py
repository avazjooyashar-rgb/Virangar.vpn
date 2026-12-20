# ============================================================
# handlers_reseller.py  [نسخه‌ی v7 + فاکتور ریالی کارت‌به‌کارت]
# پنل نمایندگی از دید کاربر:
#   - خرید حجم نمایندگی (کارت به کارت: فاکتور ریالی + تایید خودکار با
#     پیامک بانک، یا دستی با عکس رسید + تأیید ادمین وقتی گوشی آفلاینه)
#   - پنل‌های من = استخرهای حجمی که در هر پنل داره
#   - ساخت سرویس برای مشتری (نام / حجم / مدت / دستگاه + QR کد)
#   - مشتری‌ها از داخل هر پنل دیده میشن
#
# تغییرات v7:
#   - صفحه‌ی مشتری: دکمه‌ی «🔄 تمدید» (افزودن روز) و «➕ افزایش حجم»
#     (افزودن گیگ) با گزینه‌های سریع + عدد دلخواه + تأییدیه
#   - تمدید/افزایش حجم اول روی پنل اعمال میشه و بعد دیتابیس آپدیت میشه
#   - حساب‌وکتاب استخر مثل قبل «قطره‌ای» و بر اساس مصرف واقعیه
#     (کارش با reseller_billing هست)؛ برای تمدید باید موجودی استخر > 0
#     باشه و برای افزایش حجم، گیگ اضافه‌شده نباید از موجودی استخر بیشتر باشه
#   - مشتری منقضی‌شده دیگه «فعال» نشون داده نمیشه
#
# تغییرات v6:
#   - منوی اصلی نمایندگی فقط دو دکمه: خرید حجم + پنل‌های من
#   - ظاهر جدید: منوی اصلی، صفحه‌ی خرید حجم، لیست پنل‌های من
#
# تغییرات v5:
#   - حذف سرویس مشتری: اگه سرویس روی پنل وجود نداشت، همیشه از ربات
#     حذف میشه؛ اگه پنل خطای دیگه‌ای داد، «حذف اجباری» نشون داده میشه
#   - متن دکمه‌ی منو با کیبورد جدید هماهنگ شد: «💼 پنل نمایندگی»
#
# تغییرات v4:
#   - صفحه‌ی پرداخت خرید حجم نمایندگی به «فاکتور ریالی» مشترک تبدیل شد
#     (invoice_text / invoice_kb از auto_confirm.py)
#
# تغییرات v3:
#   - ورود به «پنل نمایندگی» کیبورد منوی کاربر رو دوباره تثبیت می‌کنه
#   - بعد از ساخت سرویس مشتری، همه‌چیز تو «یک پیام» میاد (QR + مشخصات + لینک)
#
# نکته‌ی طراحی: «مشتریِ نماینده» یک کاربر تلگرامی جدا نیست.
# سرویس زیر حساب خودِ نماینده ثبت میشه (reseller_id = خودِ نماینده).
# کم شدن از استخر «قطره‌ای» و بر اساس مصرف واقعی انجام میشه
# (کارش با reseller_billing هست، نه این فایل).
#
# نیازمندی:  pip install "qrcode[pil]"
# ============================================================

import io
import math
import re
import traceback
from datetime import datetime, timedelta
from html import escape as _esc

from telebot import types

from config import bot
from database import db_execute, get_setting, now
from models import get_user, internal_user_id, is_superadmin
from keyboards import user_keyboard
from pasarguard_api import (
    pasarguard_create_service,
    pasarguard_set_status,
    pasarguard_delete_service,
    pasarguard_get_user_usage,
    pasarguard_apply_renewal,
    pasarguard_apply_volume_increase,
)
from auto_confirm import prepare_card_payment, invoice_text, invoice_kb
import chat_clean as cc
import reseller_billing

try:
    import qrcode
except ImportError:  # اگه نصب نبود، لینک فقط به‌صورت متن فرستاده میشه
    qrcode = None

# فلوی چندمرحله‌ایِ «ساخت سرویس برای مشتری»
_draft = {}  # chat_id -> dict

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{2,20}$")


# ============================================================
# STYLE HELPERS
# ============================================================

RLM = "\u200f"
RLI = "\u2067"   # شروع جزیره‌ی راست‌چین
PDI = "\u2069"   # پایان جزیره
LINE = "━━━━━━━━━━━━━━"


def _seg(text):
    """هر تیکه جدا چیده میشه تا عدد و واحد از هم جدا نشن."""
    return f"{RLI}{text}{PDI}"


# ============================================================
# HELPERS
# ============================================================

def render(chat_id, text, kb, message_id=None):
    """پیام مرحله رو ادیت می‌کنه (اگه message_id بدیم) وگرنه با cc.show می‌فرسته."""
    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
            return message_id
        except Exception:
            pass
    sent = cc.show(chat_id, text, reply_markup=kb, parse_mode="HTML")
    return sent.message_id if sent else None


def _edit_screen(chat_id, text, kb):
    """برای مراحل پرسش‌وپاسخ: صفحه‌ی فعلی رو ادیت می‌کنه، وگرنه پیام جدید."""
    screen_id = cc.get_screen(chat_id)
    if screen_id:
        try:
            bot.edit_message_text(text, chat_id, screen_id, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass
    cc.show(chat_id, text, reply_markup=kb, parse_mode="HTML")


def _home_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


def _ensure_menu_keyboard(chat_id, telegram_id):
    """
    کیبورد منوی کاربر رو تثبیت می‌کنه. تلگرام کیبورد پایین رو به پیامی
    وصل می‌کنه که فرستاده؛ اگه اون پیام پاک بشه کیبورد هم ناپدید میشه.
    برای همین پیام حامل با کلید جدا (user_menu) ثبت میشه تا صفحه‌های
    پنل نمایندگی پاکش نکنن، و هر بار جای قبلی رو می‌گیره (پیام تکراری نمیشه).
    """
    try:
        cc.show(
            chat_id,
            "🤝",
            key="user_menu",
            reply_markup=user_keyboard(is_super_admin=is_superadmin(telegram_id))
        )
    except Exception:
        traceback.print_exc()


def _is_not_found(result):
    """True اگه خطای پنل یعنی این کاربر روی پنل وجود نداره."""
    err = str((result or {}).get("error", "")).lower()
    return any(k in err for k in ("404", "not found", "not exist", "یافت نشد", "پیدا نشد"))


def _get_pool(pool_id, owner_user_id):
    """
    اسم واقعیِ پنل (که فقط سوپرادمین می‌بینه) برنمی‌گرده؛
    اسمِ پلن نمایندگی به‌عنوان برچسب استخر نشون داده میشه.
    """
    return db_execute("""
    SELECT reseller_panels.*, reseller_plans.name AS pool_label
    FROM reseller_panels
    LEFT JOIN reseller_plans ON reseller_plans.id = reseller_panels.reseller_plan_id
    WHERE reseller_panels.id=? AND reseller_panels.user_id=?
    """, (pool_id, owner_user_id), fetchone=True)


def _pool_label(pool):
    try:
        label = pool["pool_label"]
    except (IndexError, KeyError):
        label = None
    if label:
        return label
    plan_id = pool["reseller_plan_id"] if "reseller_plan_id" in pool.keys() else None
    if plan_id:
        plan = db_execute("SELECT name FROM reseller_plans WHERE id=?", (plan_id,), fetchone=True)
        if plan and plan["name"]:
            return plan["name"]
    return f"استخر #{pool['id']}"


def _progress_bar(used, total, length=10):
    total = total or 0
    if total <= 0:
        pct = 0
    else:
        pct = min(1, max(0, used) / total)
    filled = int(pct * length)
    return "🟩" * filled + "⬜️" * (length - filled) + f"  {int(pct * 100)}٪"


def _fmt_gb(value):
    value = float(value or 0)
    if value == int(value):
        return f"{int(value)}"
    return f"{value:.2f}"


def _qr_bio(link):
    if not qrcode or not link:
        return None
    try:
        img = qrcode.make(link)
        bio = io.BytesIO()
        img.save(bio, format="PNG")
        bio.seek(0)
        return bio
    except Exception:
        traceback.print_exc()
        return None


def _send_qr_message(chat_id, link, caption, kb=None):
    """
    یک پیام واحد: QR کد بالا، و کپشن (مشخصات + لینک اشتراک) زیرش.
    اگه کپشن از حد تلگرام (۱۰۲۴ کاراکتر) بلندتر بشه، QR و بعدش متن
    جدا فرستاده میشه (همچنان QR بالا و لینک پایین).
    """
    bio = _qr_bio(link)
    if bio:
        try:
            if len(caption) <= 1000:
                bot.send_photo(
                    chat_id, bio, caption=caption,
                    parse_mode="HTML", reply_markup=kb
                )
                return True
            bot.send_photo(chat_id, bio)
        except Exception:
            traceback.print_exc()
    bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=kb)
    return False


def _send_qr(chat_id, link, username):
    """QR کد + لینک اشتراک یک سرویس (QR بالا، لینک پایین، یک پیام)."""
    caption = (
        f"📱 <b>QR کد اشتراک</b> — <code>{_esc(str(username))}</code>\n\n"
        "🔗 لینک اشتراک:\n"
        f"<code>{_esc(link)}</code>"
    )
    _send_qr_message(chat_id, link, caption)


def _unique_of(payment):
    """مبلغ یکتای پرداخت (اگه ستونش هست و مقدار داره)، وگرنه None."""
    try:
        if "unique_amount" in payment.keys():
            return payment["unique_amount"]
    except Exception:
        pass
    return None


# ============================================================
# MAIN MENU
# ============================================================

def _reseller_menu_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💎 خرید حجم نمایندگی", callback_data="res_buy"))
    kb.add(types.InlineKeyboardButton("🚀 پنل‌های من", callback_data="res_pools"))
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


_MENU_TEXT = (
    "💼 <b>پنل نمایندگی</b>\n"
    f"{LINE}\n"
    "بدون هیچ دانش برنامه‌نویسی، پنل خودت رو بساز و کسب‌وکارت رو شروع کن 🌩"
)


@bot.message_handler(func=lambda m: m.text == "💼 پنل نمایندگی")
def reseller_menu(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    cc.drop(message)
    # کیبورد منو همیشه دوباره تثبیت میشه تا تو پنل نمایندگی ناپدید نشه
    _ensure_menu_keyboard(message.chat.id, message.from_user.id)
    cc.show(message.chat.id, _MENU_TEXT, reply_markup=_reseller_menu_markup(), parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data == "res_menu")
def res_menu_cb(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _draft.pop(call.message.chat.id, None)
    render(call.message.chat.id, _MENU_TEXT, _reseller_menu_markup(), call.message.message_id)


# ============================================================
# BUY RESELLER VOLUME
# ============================================================

def _show_buy_list(chat_id, message_id):
    plans = db_execute("""
    SELECT reseller_plans.*, panels.name AS panel_name
    FROM reseller_plans
    LEFT JOIN panels ON panels.id = reseller_plans.panel_id
    WHERE reseller_plans.active=1
    ORDER BY reseller_plans.id
    """, fetchall=True) or []

    kb = types.InlineKeyboardMarkup()

    if not plans:
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))
        render(chat_id, "📭 فعلاً پلن نمایندگی‌ای تعریف نشده.", kb, message_id)
        return

    for plan in plans:
        kb.add(types.InlineKeyboardButton(f"{RLM}🚀 {plan['name']}", callback_data=f"resplan:{plan['id']}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))

    render(
        chat_id,
        "💎 <b>خرید حجم نمایندگی</b>\n"
        f"{LINE}\n"
        "یکی از سرویس‌ها رو انتخاب کن 👇",
        kb, message_id
    )


@bot.callback_query_handler(func=lambda call: call.data == "res_buy")
def res_buy(call):
    bot.answer_callback_query(call.id)
    _show_buy_list(call.message.chat.id, call.message.message_id)


def _plan_tiers(plan_id):
    return db_execute(
        "SELECT * FROM reseller_plan_tiers WHERE plan_id=? ORDER BY sort_order, volume_gb",
        (plan_id,), fetchall=True
    ) or []


def _show_plan(chat_id, message_id, plan_id):
    """False برمی‌گردونه اگه پلن پیدا نشد."""
    plan = db_execute("""
    SELECT reseller_plans.*, panels.name AS panel_name
    FROM reseller_plans
    LEFT JOIN panels ON panels.id = reseller_plans.panel_id
    WHERE reseller_plans.id=? AND reseller_plans.active=1
    """, (plan_id,), fetchone=True)

    if not plan:
        return False

    tiers = _plan_tiers(plan_id)
    has_custom = bool(plan["price_per_gb"] and plan["price_per_gb"] > 0)

    kb = types.InlineKeyboardMarkup()
    for tier in tiers:
        text = (
            f"{RLM}📦 "
            f"{_seg(_fmt_gb(tier['volume_gb']) + ' گیگ')} ┃ "
            f"{_seg(format(tier['price'], ',') + ' تومان')}"
        )
        kb.add(types.InlineKeyboardButton(text, callback_data=f"respaytier:{tier['id']}"))
    if has_custom:
        kb.add(types.InlineKeyboardButton("✨ حجم دلخواه", callback_data=f"rescustomvol:{plan_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_buy"))

    lines = [f"💎 <b>{plan['name']}</b>", LINE]
    if not tiers and not has_custom:
        lines.append("📭 فعلاً هیچ گزینه‌ی خریدی براش تعریف نشده.")
    else:
        if tiers:
            lines.append("📦 یکی از حجم‌های آماده رو انتخاب کن 👇")
        if has_custom:
            lines.append(
                f"✨ یا حجم دلخواه (حداقل {_fmt_gb(plan['custom_min_gb'] or 300)} گیگ، "
                f"هر گیگ {plan['price_per_gb']:,} تومان)"
            )
    lines.append(LINE)
    lines.append("♾ بدون محدودیت زمانی")
    lines.append("➕ هر خرید جدید به حجم قبلیت اضافه میشه")

    render(chat_id, "\n".join(lines), kb, message_id)
    return True


@bot.callback_query_handler(func=lambda call: call.data.startswith("resplan:"))
def resplan_detail(call):
    plan_id = int(call.data.split(":")[1])
    if not _show_plan(call.message.chat.id, call.message.message_id, plan_id):
        bot.answer_callback_query(call.id, "این پلن دیگر موجود نیست.", show_alert=True)
        return
    bot.answer_callback_query(call.id)


def _start_payment(chat_id, message_id, back_cb, volume_gb, price, reseller_plan_id, telegram_id):
    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")

    if not card:
        cc.show(chat_id, "❌ پرداخت کارت به کارت فعلاً تنظیم نشده.")
        return

    # هر انتظار قبلیِ این کاربر برای خرید نمایندگی منقضی بشه (مبلغ یکتاش آزاد میشه)
    user_id = internal_user_id(telegram_id)
    db_execute(
        "UPDATE payments SET status='expired', updated_at=? "
        "WHERE user_id=? AND status='awaiting' AND type='reseller'",
        (now(), user_id)
    )
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method,
     type, reseller_plan_id, reseller_volume_gb,
     status, created_at, updated_at)
    VALUES (?, NULL, ?, 'manual', 'reseller', ?, ?, 'awaiting', ?, ?)
    """, (user_id, price, reseller_plan_id, volume_gb, now(), now()))
    payment_id = db_execute(
        "SELECT id FROM payments WHERE user_id=? AND status='awaiting' "
        "AND type='reseller' ORDER BY id DESC LIMIT 1",
        (user_id,), fetchone=True
    )["id"]

    # None => گوشی آفلاین / تایید خودکار خاموش / مبلغ آزاد نمونده => حالت دستی
    pay_amount = prepare_card_payment(payment_id, price)
    auto = pay_amount is not None

    # فاکتور ریالی (دقیقاً همون ظاهر فاکتور خرید پلن)
    text = invoice_text(
        payment_id, "خرید حجم نمایندگی", price,
        pay_amount if auto else price, card, holder, auto,
        detail_lines=[f"📦 حجم: <b>{_fmt_gb(volume_gb)} GB</b>"],
    )
    render(chat_id, text, invoice_kb(payment_id, auto), message_id)
    bot.register_next_step_handler_by_chat_id(
        chat_id, respay_receipt, reseller_plan_id, volume_gb, price, back_cb, payment_id
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("respaytier:"))
def respaytier_start(call):
    tier_id = int(call.data.split(":")[1])
    tier = db_execute("SELECT * FROM reseller_plan_tiers WHERE id=?", (tier_id,), fetchone=True)
    if not tier:
        bot.answer_callback_query(call.id, "این گزینه دیگر موجود نیست.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _start_payment(
        call.message.chat.id, call.message.message_id,
        back_cb=f"resplan:{tier['plan_id']}",
        volume_gb=tier["volume_gb"], price=tier["price"],
        reseller_plan_id=tier["plan_id"],
        telegram_id=call.from_user.id
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("rescustomvol:"))
def rescustomvol_start(call):
    plan_id = int(call.data.split(":")[1])
    plan = db_execute("SELECT * FROM reseller_plans WHERE id=? AND active=1", (plan_id,), fetchone=True)
    if not plan or not plan["price_per_gb"]:
        bot.answer_callback_query(call.id, "این پلن حجم دلخواه نداره.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    min_gb = plan["custom_min_gb"] or 300

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resplan:{plan_id}"))

    render(
        chat_id,
        f"✨ چند گیگ می‌خوای؟ (فقط عدد، حداقل {_fmt_gb(min_gb)} گیگ)\n\n"
        f"💰 هر گیگ: {plan['price_per_gb']:,} تومان",
        kb, call.message.message_id
    )
    bot.register_next_step_handler_by_chat_id(chat_id, _customvol_amount, plan_id)


def _customvol_amount(message, plan_id):
    chat_id = message.chat.id
    cc.drop(message)

    plan = db_execute("SELECT * FROM reseller_plans WHERE id=? AND active=1", (plan_id,), fetchone=True)
    kb_back = types.InlineKeyboardMarkup()
    kb_back.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resplan:{plan_id}"))

    if not plan or not plan["price_per_gb"]:
        _edit_screen(chat_id, "❌ این پلن دیگه موجود نیست.", kb_back)
        return

    min_gb = plan["custom_min_gb"] or 300
    text_raw = (message.text or "").strip().replace(",", "")

    try:
        amount = float(text_raw)
        if not math.isfinite(amount):
            amount = -1
    except ValueError:
        amount = -1

    if amount < min_gb:
        _edit_screen(chat_id, f"❌ حداقل {_fmt_gb(min_gb)} گیگ باید باشه. دوباره یه عدد بفرست:", kb_back)
        bot.register_next_step_handler_by_chat_id(chat_id, _customvol_amount, plan_id)
        return

    price = round(amount * plan["price_per_gb"])

    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ تایید و پرداخت", callback_data=f"rescustomvol_go:{plan_id}:{amount:g}"),
        types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resplan:{plan_id}"),
    )
    _edit_screen(
        chat_id,
        f"📦 حجم: <b>{_fmt_gb(amount)} GB</b>\n"
        f"💰 مبلغ: <b>{price:,} تومان</b>\n\n"
        "تایید می‌کنی؟",
        kb
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("rescustomvol_go:"))
def rescustomvol_go(call):
    try:
        _, plan_id, amount = call.data.split(":")
        plan_id = int(plan_id)
        amount = float(amount)
    except ValueError:
        bot.answer_callback_query(call.id, "داده نامعتبر.", show_alert=True)
        return

    plan = db_execute("SELECT * FROM reseller_plans WHERE id=? AND active=1", (plan_id,), fetchone=True)
    if not plan or not plan["price_per_gb"]:
        bot.answer_callback_query(call.id, "این پلن دیگه موجود نیست.", show_alert=True)
        return

    # callback_data از سمت کاربر قابل دست‌کاریه؛ حداقل رو دوباره چک می‌کنیم
    min_gb = plan["custom_min_gb"] or 300
    if not math.isfinite(amount) or amount < min_gb:
        bot.answer_callback_query(call.id, f"حداقل {_fmt_gb(min_gb)} گیگ.", show_alert=True)
        return

    price = round(amount * plan["price_per_gb"])
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _start_payment(
        call.message.chat.id, call.message.message_id,
        back_cb=f"resplan:{plan_id}",
        volume_gb=amount, price=price, reseller_plan_id=plan_id,
        telegram_id=call.from_user.id
    )


def respay_receipt(message, reseller_plan_id, volume_gb, price, back_cb, payment_id):
    chat_id = message.chat.id
    cc.drop(message)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 انصراف", callback_data=back_cb))

    if not message.photo:
        _edit_screen(chat_id, "❌ فقط تصویر رسید رو بفرست.", kb)
        bot.register_next_step_handler_by_chat_id(
            chat_id, respay_receipt, reseller_plan_id, volume_gb, price, back_cb, payment_id
        )
        return

    user_id = internal_user_id(message.from_user.id)
    file_id = message.photo[-1].file_id

    ok_kb = types.InlineKeyboardMarkup()
    ok_kb.add(types.InlineKeyboardButton("🔙 بازگشت به پنل نمایندگی", callback_data="res_menu"))

    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment or payment["user_id"] != user_id:
        _edit_screen(chat_id, "❌ این درخواست دیگر معتبر نیست. دوباره از اول شروع کن.", ok_kb)
        return
    if payment["status"] == "approved":
        _edit_screen(chat_id, "✅ پرداختت قبلاً تأیید شده.", ok_kb)
        return

    db_execute(
        "UPDATE payments SET receipt_file_id=?, receipt_type='photo', "
        "status='pending', updated_at=? WHERE id=? AND status='awaiting'",
        (file_id, now(), payment_id)
    )

    # اگه همین لحظه خودکار تأیید شد یا درخواست منقضی/لغو شده بود، پیام اشتباه نشون ندیم
    fresh = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not fresh or fresh["status"] != "pending":
        if fresh and fresh["status"] == "approved":
            return  # پیام «خرید تأیید شد» جداگانه برای کاربر فرستاده میشه
        _edit_screen(chat_id, "❌ این فاکتور دیگر معتبر نیست (لغو یا منقضی شده). دوباره از اول شروع کن.", ok_kb)
        return

    if _unique_of(fresh):
        text = (
            "✅ رسید ثبت شد.\n\n"
            "⏳ اگه واریز با مبلغ دقیق انجام شده باشه خودکار تأیید میشه و حجم به استخرت اضافه میشه؛ "
            "وگرنه منتظر تأیید مدیریت باش."
        )
    else:
        text = "✅ رسید ثبت شد.\n\n⏳ بعد از تأیید مدیریت، حجم به استخرت اضافه میشه."

    _edit_screen(chat_id, text, ok_kb)


# ============================================================
# تأیید پرداخت (صدا زده میشه از handlers_payment.py بعد از approve)
# ============================================================

def apply_reseller_topup(payment):
    """
    بعد از تأیید (ادمین یا خودکار): حجمِ خریداری‌شده به استخر نماینده
    تو همون پنل اضافه میشه (اگه استخری نباشه، ساخته میشه).
    توجه: جلوگیری از تأیید دوباره‌ی یک پرداخت (idempotency) تو
    handlers_payment.py انجام میشه (قفل + چک وضعیت قبل از صدا زدن
    این تابع).
    """
    reseller_plan_id = payment["reseller_plan_id"] if "reseller_plan_id" in payment.keys() else None
    if not reseller_plan_id:
        return False, "پلن نمایندگی نامعتبر است"

    rplan = db_execute("SELECT * FROM reseller_plans WHERE id=?", (reseller_plan_id,), fetchone=True)
    if not rplan:
        return False, "پلن نمایندگی پیدا نشد"

    panel_id = rplan["panel_id"]
    if not panel_id:
        return False, "این پلن نمایندگی به هیچ پنلی وصل نیست"

    volume = payment["reseller_volume_gb"] if "reseller_volume_gb" in payment.keys() else None
    if not volume:
        volume = rplan["volume_gb"] or 0
    user_id = payment["user_id"]

    pool = db_execute(
        "SELECT * FROM reseller_panels WHERE user_id=? AND panel_id=?",
        (user_id, panel_id), fetchone=True
    )

    if pool:
        # اتمیک: خوندن و نوشتن جدا نیست
        db_execute("""
        UPDATE reseller_panels
        SET balance = COALESCE(balance, 0) + ?,
            total_purchased = COALESCE(total_purchased, 0) + ?,
            active=1, updated_at=?
        WHERE id=?
        """, (volume, volume, now(), pool["id"]))
    else:
        db_execute("""
        INSERT INTO reseller_panels
        (user_id, reseller_plan_id, panel_id, name, balance, total_purchased, active, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)
        """, (user_id, reseller_plan_id, panel_id, rplan["name"], volume, volume, now(), now()))

    db_execute("UPDATE users SET is_reseller=1 WHERE id=?", (user_id,))

    user = db_execute("SELECT * FROM users WHERE id=?", (user_id,), fetchone=True)
    if user:
        try:
            bot.send_message(
                user["telegram_id"],
                "✅ <b>خرید حجم نمایندگی تأیید شد!</b>\n\n"
                f"➕ {_fmt_gb(volume)} گیگ به استخر «{rplan['name']}» اضافه شد.",
                parse_mode="HTML",
                reply_markup=_home_markup()
            )
        except Exception:
            pass

    return True, "ok"


# ============================================================
# MY POOLS  (پنل‌های من)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "res_pools")
def res_pools(call):
    bot.answer_callback_query(call.id)
    user_id = internal_user_id(call.from_user.id)

    pools = db_execute("""
    SELECT reseller_panels.*, reseller_plans.name AS pool_label
    FROM reseller_panels
    LEFT JOIN reseller_plans ON reseller_plans.id = reseller_panels.reseller_plan_id
    WHERE reseller_panels.user_id=?
    ORDER BY reseller_panels.id DESC
    """, (user_id,), fetchall=True) or []

    kb = types.InlineKeyboardMarkup()

    if not pools:
        kb.add(types.InlineKeyboardButton("💎 خرید حجم نمایندگی", callback_data="res_buy"))
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))
        render(
            call.message.chat.id,
            "🚀 <b>پنل‌های من</b>\n"
            f"{LINE}\n"
            "📭 هنوز هیچ پنلی نداری.\n"
            "با خرید حجم نمایندگی اولین پنلت ساخته میشه 👇",
            kb, call.message.message_id
        )
        return

    total_balance = 0
    for pool in pools:
        balance = pool["balance"] or 0
        total_balance += balance
        icon = "🟢" if pool["active"] and balance > 0 else "🔴"
        text = f"{RLM}{icon} {_pool_label(pool)} ┃ {_seg(_fmt_gb(balance) + ' گیگ')}"
        kb.add(types.InlineKeyboardButton(text, callback_data=f"respool:{pool['id']}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))

    render(
        call.message.chat.id,
        "🚀 <b>پنل‌های من</b>\n"
        f"{LINE}\n"
        f"💾 مجموع حجم باقی‌مانده: <b>{_fmt_gb(total_balance)} گیگ</b>\n"
        "👇 یکی از پنل‌ها رو انتخاب کن",
        kb, call.message.message_id
    )


def _pool_customer_stats(pool):
    row = db_execute("""
    SELECT COUNT(*) AS total, SUM(CASE WHEN status='active' THEN 1 ELSE 0 END) AS active
    FROM services
    WHERE reseller_id=? AND panel_id=?
    """, (pool["user_id"], pool["panel_id"]), fetchone=True)
    total = (row["total"] if row else 0) or 0
    active = (row["active"] if row else 0) or 0
    return active, total


def _render_pool_detail(chat_id, pool_id, message_id=None, online_note=None):
    pool = db_execute("""
    SELECT reseller_panels.*, reseller_plans.name AS pool_label
    FROM reseller_panels
    LEFT JOIN reseller_plans ON reseller_plans.id = reseller_panels.reseller_plan_id
    WHERE reseller_panels.id=?
    """, (pool_id,), fetchone=True)

    if not pool:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_pools"))
        render(chat_id, "❌ این استخر دیگه وجود نداره.", kb, message_id)
        return

    active_customers, total_customers = _pool_customer_stats(pool)

    balance = pool["balance"] or 0
    total_purchased = pool["total_purchased"] or 0
    used = max(0, total_purchased - balance)

    is_on = pool["active"] and balance > 0
    status_line = "🟢 فعال" if is_on else "🔴 تموم‌شده / غیرفعال"

    kb = types.InlineKeyboardMarkup()
    if balance > 0:
        kb.add(types.InlineKeyboardButton("➕ ساخت کانفیگ جدید", callback_data=f"resnew:{pool_id}"))

    kb.row(
        types.InlineKeyboardButton("👥 مشتری‌های این پنل", callback_data=f"respoolcust:{pool_id}"),
        types.InlineKeyboardButton("📶 آنلاین الان", callback_data=f"respoolonline:{pool_id}"),
    )
    kb.row(
        types.InlineKeyboardButton("🔄 بروزرسانی مصرف", callback_data=f"respoolrefresh:{pool_id}"),
        types.InlineKeyboardButton("📊 گراف مصرف روزانه", callback_data=f"respoolchart:{pool_id}"),
    )
    kb.row(
        types.InlineKeyboardButton("⏸ خاموش کردن همه", callback_data=f"respoolpause:{pool_id}"),
        types.InlineKeyboardButton("▶️ روشن کردن همه", callback_data=f"respoolresume:{pool_id}"),
    )
    kb.add(types.InlineKeyboardButton("🔋 تمدید / افزایش حجم", callback_data=f"respooltopup:{pool_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_pools"))

    text = (
        f"🖥 <b>{_pool_label(pool)}</b>\n\n"
        f"وضعیت: {status_line}\n\n"
        f"📊 <b>مصرف از استخر</b>\n"
        f"{_progress_bar(used, total_purchased)}\n"
        f"مصرف‌شده: {_fmt_gb(used)} GB از {_fmt_gb(total_purchased)} GB\n"
        f"باقیمونده: <b>{_fmt_gb(balance)} GB</b>\n\n"
        f"👥 مشتری‌ها: {active_customers} فعال از {total_customers} کل"
    )
    if online_note:
        text += f"\n\n{online_note}"

    render(chat_id, text, kb, message_id)


def _report_error(call, where, exc):
    """خطا رو تو لاگ سرور چاپ می‌کنه و متنش رو تو چت نشون میده تا دیباگ راحت باشه."""
    traceback.print_exc()
    try:
        bot.send_message(
            call.message.chat.id,
            f"⚠️ خطا ({where}):\n<code>{type(exc).__name__}: {exc}</code>",
            parse_mode="HTML"
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("respool:"))
def respool_detail(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id)
        _render_pool_detail(call.message.chat.id, pool_id, call.message.message_id)
    except Exception as e:
        _report_error(call, "باز کردن پنل", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolrefresh:"))
def respool_refresh(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال بروزرسانی مصرف...")
        try:
            reseller_billing.refresh_pool(pool_id)
        except Exception:
            traceback.print_exc()
        _render_pool_detail(call.message.chat.id, pool_id, call.message.message_id)
    except Exception as e:
        _report_error(call, "بروزرسانی", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolonline:"))
def respool_online(call):
    """شمارشِ تخمینیِ «آنلاین الان»؛ اگه مشتری زیاد باشه ممکنه چند ثانیه طول بکشه."""
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال چک کردن وضعیت آنلاین...")

        panel = db_execute("SELECT * FROM panels WHERE id=?", (pool["panel_id"],), fetchone=True)
        services = db_execute(
            "SELECT * FROM services WHERE reseller_id=? AND panel_id=? AND status='active'",
            (pool["user_id"], pool["panel_id"]), fetchall=True
        ) or []

        online_count = 0
        checked = 0
        if panel:
            for svc in services:
                if not svc["username"]:
                    continue
                try:
                    usage = pasarguard_get_user_usage(panel, svc["username"])
                except Exception:
                    continue
                checked += 1
                if usage.get("success") and usage.get("online"):
                    online_count += 1

        note = f"📶 آنلاین الان (تخمینی): <b>{online_count}</b> از {checked} مشتری فعال"
        _render_pool_detail(call.message.chat.id, pool_id, call.message.message_id, online_note=note)
    except Exception as e:
        _report_error(call, "آنلاین", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolpause:"))
def respool_pause_all(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        panel = db_execute("SELECT * FROM panels WHERE id=?", (pool["panel_id"],), fetchone=True)
        services = db_execute(
            "SELECT * FROM services WHERE reseller_id=? AND panel_id=? AND status='active'",
            (pool["user_id"], pool["panel_id"]), fetchall=True
        ) or []

        if not services:
            bot.answer_callback_query(call.id, "سرویس فعالی نیست.", show_alert=True)
            return

        bot.answer_callback_query(call.id, f"⏳ در حال خاموش کردن {len(services)} سرویس...")

        done = 0
        failed = 0
        for svc in services:
            if panel and svc["username"]:
                try:
                    result = pasarguard_set_status(panel, svc["username"], enabled=False)
                    if not result.get("success"):
                        failed += 1
                        continue
                except Exception:
                    failed += 1
                    continue
            db_execute("UPDATE services SET status='disabled', updated_at=? WHERE id=?", (now(), svc["id"]))
            done += 1

        note = f"⏸ {done} سرویس خاموش شد."
        if failed:
            note += f"\n⚠️ {failed} سرویس خاموش نشد (خطای پنل)."
        _render_pool_detail(call.message.chat.id, pool_id, call.message.message_id, online_note=note)
    except Exception as e:
        _report_error(call, "خاموش کردن همه", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolresume:"))
def respool_resume_all(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        if (pool["balance"] or 0) <= 0:
            bot.answer_callback_query(call.id, "❌ این استخر موجودی نداره، اول شارژش کن.", show_alert=True)
            return

        panel = db_execute("SELECT * FROM panels WHERE id=?", (pool["panel_id"],), fetchone=True)
        services = db_execute(
            "SELECT * FROM services WHERE reseller_id=? AND panel_id=? AND status!='active'",
            (pool["user_id"], pool["panel_id"]), fetchall=True
        ) or []

        if not services:
            bot.answer_callback_query(call.id, "سرویس خاموشی نیست.", show_alert=True)
            return

        bot.answer_callback_query(call.id, f"⏳ در حال روشن کردن {len(services)} سرویس...")

        done = 0
        failed = 0
        for svc in services:
            if panel and svc["username"]:
                try:
                    result = pasarguard_set_status(panel, svc["username"], enabled=True)
                    if not result.get("success"):
                        failed += 1
                        continue
                except Exception:
                    failed += 1
                    continue
            db_execute("UPDATE services SET status='active', updated_at=? WHERE id=?", (now(), svc["id"]))
            done += 1

        db_execute("UPDATE reseller_panels SET active=1 WHERE id=?", (pool["id"],))
        note = f"▶️ {done} سرویس روشن شد."
        if failed:
            note += f"\n⚠️ {failed} سرویس روشن نشد (خطای پنل)."
        _render_pool_detail(call.message.chat.id, pool_id, call.message.message_id, online_note=note)
    except Exception as e:
        _report_error(call, "روشن کردن همه", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respooltopup:"))
def respool_topup(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id)
        chat_id, message_id = call.message.chat.id, call.message.message_id

        if pool["reseller_plan_id"]:
            if _show_plan(chat_id, message_id, pool["reseller_plan_id"]):
                return

        # پلن اصلی دیگه فعال نیست یا مشخص نیست → لیست کلی خرید
        _show_buy_list(chat_id, message_id)
    except Exception as e:
        _report_error(call, "افزایش حجم", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolchart:"))
def respool_chart(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id)

        rows = db_execute("""
        SELECT substr(created_at, 1, 10) AS day, SUM(amount_gb) AS total
        FROM reseller_usage_log
        WHERE reseller_panel_id=?
        GROUP BY day
        ORDER BY day DESC
        LIMIT 7
        """, (pool_id,), fetchall=True) or []
        rows = list(reversed(rows))

        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

        if not rows:
            render(call.message.chat.id, "📊 هنوز مصرفی ثبت نشده که نموداری نشونت بدم.", kb, call.message.message_id)
            return

        max_val = max((r["total"] or 0) for r in rows) or 1
        bar_width = 12
        lines = [f"📊 <b>مصرف {len(rows)} روز اخیر — {_pool_label(pool)}</b>\n"]
        for r in rows:
            val = r["total"] or 0
            filled = max(1, round((val / max_val) * bar_width)) if val > 0 else 0
            bar = "🟩" * filled + "⬜️" * (bar_width - filled)
            lines.append(f"<code>{r['day']}</code>  {bar}  {_fmt_gb(val)}GB")

        total_week = sum((r["total"] or 0) for r in rows)
        lines.append(f"\nجمع این بازه: <b>{_fmt_gb(total_week)} GB</b>")

        render(call.message.chat.id, "\n".join(lines), kb, call.message.message_id)
    except Exception as e:
        _report_error(call, "گراف مصرف", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("respoolcust:"))
def respool_customers(call):
    try:
        pool_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        services = db_execute("""
        SELECT * FROM services
        WHERE reseller_id=? AND panel_id=?
        ORDER BY id DESC
        LIMIT 50
        """, (pool["user_id"], pool["panel_id"]), fetchall=True) or []

        bot.answer_callback_query(call.id)
        kb = types.InlineKeyboardMarkup()

        if not services:
            kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))
            render(call.message.chat.id, "📭 هنوز برای این پنل مشتری‌ای نساختی.", kb, call.message.message_id)
            return

        for svc in services:
            icon = "🟢" if svc["status"] == "active" else "🔴"
            kb.add(types.InlineKeyboardButton(
                f"{icon} {svc['username']}",
                callback_data=f"rescust:{svc['id']}:respoolcust:{pool_id}"
            ))
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

        render(
            call.message.chat.id,
            f"👥 <b>مشتری‌های {_pool_label(pool)}</b>\n\nروی هرکدوم بزن:",
            kb, call.message.message_id
        )
    except Exception as e:
        _report_error(call, "لیست مشتری‌ها", e)


# ============================================================
# CREATE CUSTOMER SERVICE  (ساخت کانفیگ)
# نام → حجم → مدت → دستگاه → تأیید → ساخت + (QR + مشخصات + لینک) تو یک پیام
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("resnew:"))
def resnew_start(call):
    pool_id = int(call.data.split(":")[1])
    user_id = internal_user_id(call.from_user.id)
    pool = _get_pool(pool_id, user_id)

    if not pool or (pool["balance"] or 0) <= 0:
        bot.answer_callback_query(call.id, "این استخر موجودی نداره.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    _draft.pop(chat_id, None)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

    render(
        chat_id,
        "🏷 یه نام دلخواه برای این مشتری بفرست (فقط حروف/عدد انگلیسی، بدون فاصله):\n\n"
        "مثال: <code>ali</code>",
        kb,
        call.message.message_id
    )
    bot.register_next_step_handler_by_chat_id(chat_id, resnew_name, pool_id)


def _sanitize_customer_name(owner_id, raw):
    return f"res{owner_id}_{raw}"


def resnew_name(message, pool_id):
    chat_id = message.chat.id
    cc.drop(message)
    user_id = internal_user_id(message.from_user.id)
    pool = _get_pool(pool_id, user_id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

    def _reask(text):
        _edit_screen(chat_id, text, kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resnew_name, pool_id)

    if not pool or (pool["balance"] or 0) <= 0:
        cc.show(chat_id, "❌ این استخر دیگه موجودی نداره.", reply_markup=_home_markup())
        return

    raw = (message.text or "").strip().lower()
    if not USERNAME_PATTERN.match(raw):
        _reask("❌ نام نامعتبره. فقط حروف/عدد انگلیسی و بدون فاصله (۲ تا ۲۰ کاراکتر). دوباره بفرست:")
        return

    final_username = _sanitize_customer_name(user_id, raw)
    exists = db_execute("SELECT id FROM services WHERE username=?", (final_username,), fetchone=True)
    if exists:
        _reask(f"❌ نام «{raw}» قبلاً استفاده شده. یه نام دیگه بفرست:")
        return

    _draft[chat_id] = {"pool_id": pool_id, "raw": raw}

    _edit_screen(
        chat_id,
        "📊 این مشتری چند گیگ داشته باشه؟ (فقط عدد)\n\n"
        f"باقیمونده‌ی استخرت: {_fmt_gb(pool['balance'])} گیگ",
        kb
    )
    bot.register_next_step_handler_by_chat_id(chat_id, resnew_volume, pool_id)


def resnew_volume(message, pool_id):
    chat_id = message.chat.id
    cc.drop(message)
    draft = _draft.get(chat_id)
    if not draft:
        return

    user_id = internal_user_id(message.from_user.id)
    pool = _get_pool(pool_id, user_id)
    balance = (pool["balance"] or 0) if pool else 0

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

    def _reask(text):
        _edit_screen(chat_id, text, kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resnew_volume, pool_id)

    text = (message.text or "").strip().replace(",", ".")
    try:
        volume = float(text)
        if not math.isfinite(volume) or volume <= 0:
            raise ValueError
    except ValueError:
        _reask("❌ فقط عدد بزرگ‌تر از صفر بفرست:")
        return

    if volume > balance:
        _reask(f"❌ حجم مشتری نمی‌تونه از باقیمونده‌ی استخر ({_fmt_gb(balance)} گیگ) بیشتر باشه. یه عدد کمتر بفرست:")
        return

    draft["volume"] = volume
    _edit_screen(chat_id, "⏳ چند روز اعتبار داشته باشه؟ (فقط عدد)", kb)
    bot.register_next_step_handler_by_chat_id(chat_id, resnew_duration, pool_id)


def resnew_duration(message, pool_id):
    chat_id = message.chat.id
    cc.drop(message)
    draft = _draft.get(chat_id)
    if not draft:
        return

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0 or int(text) > 3650:
        _edit_screen(chat_id, "❌ فقط عدد روز (بین ۱ تا ۳۶۵۰) بفرست:", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resnew_duration, pool_id)
        return

    draft["duration"] = int(text)
    _edit_screen(chat_id, "📱 چند تا دستگاه همزمان مجاز باشه؟ (فقط عدد)", kb)
    bot.register_next_step_handler_by_chat_id(chat_id, resnew_devices, pool_id)


def resnew_devices(message, pool_id):
    chat_id = message.chat.id
    cc.drop(message)
    draft = _draft.get(chat_id)
    if not draft:
        return

    user_id = internal_user_id(message.from_user.id)
    pool = _get_pool(pool_id, user_id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"respool:{pool_id}"))

    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0 or int(text) > 100:
        _edit_screen(chat_id, "❌ فقط عدد بزرگ‌تر از صفر (حداکثر ۱۰۰) بفرست:", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resnew_devices, pool_id)
        return

    draft["devices"] = int(text)

    if not pool or (pool["balance"] or 0) <= 0:
        _draft.pop(chat_id, None)
        cc.show(chat_id, "❌ این استخر دیگه موجودی نداره.", reply_markup=_home_markup())
        return

    final_username = _sanitize_customer_name(user_id, draft["raw"])
    kb2 = types.InlineKeyboardMarkup()
    kb2.row(
        types.InlineKeyboardButton("✅ بساز", callback_data="resmk_confirm"),
        types.InlineKeyboardButton("❌ انصراف", callback_data=f"respool:{pool_id}"),
    )

    _edit_screen(
        chat_id,
        "🔎 <b>مشخصات سرویس مشتری</b>\n\n"
        f"🏷 استخر: {_pool_label(pool)}\n"
        f"👤 نام کاربری: <code>{final_username}</code>\n"
        f"📊 حجم: {_fmt_gb(draft['volume'])} گیگ\n"
        f"⏳ مدت: {draft['duration']} روز\n"
        f"📱 دستگاه: {draft['devices']}\n\n"
        "مصرف واقعی این مشتری از استخرت کم میشه. تایید می‌کنی؟",
        kb2
    )


@bot.callback_query_handler(func=lambda call: call.data == "resmk_confirm")
def resnew_confirm(call):
    chat_id = call.message.chat.id

    # pop اتمیک: دابل‌کلیک فقط یک بار از این‌جا رد میشه
    draft = _draft.pop(chat_id, None)
    if not draft:
        bot.answer_callback_query(call.id, "⛔ این مرحله منقضی شده یا قبلاً ثبت شده.", show_alert=True)
        return

    try:
        pool_id = draft["pool_id"]
        user_id = internal_user_id(call.from_user.id)
        pool = _get_pool(pool_id, user_id)

        if not pool or (pool["balance"] or 0) <= 0:
            bot.answer_callback_query(call.id, "این استخر دیگه موجودی نداره.", show_alert=True)
            return

        if draft["volume"] > (pool["balance"] or 0):
            bot.answer_callback_query(call.id, "حجم از موجودی استخر بیشتره.", show_alert=True)
            return

        panel = db_execute("SELECT * FROM panels WHERE id=?", (pool["panel_id"],), fetchone=True)
        if not panel:
            bot.answer_callback_query(call.id, "پنل این استخر پیدا نشد.", show_alert=True)
            return

        final_username = _sanitize_customer_name(user_id, draft["raw"])
        if db_execute("SELECT id FROM services WHERE username=?", (final_username,), fetchone=True):
            bot.answer_callback_query(call.id, "این نام همین الان گرفته شد، از اول با یه نام دیگه امتحان کن.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال ساخت سرویس...")
        try:
            bot.edit_message_text("⏳ در حال ساخت سرویس...", chat_id, call.message.message_id)
        except Exception:
            pass

        fake_plan = {
            "name": f"Reseller:{pool_id}",
            "price": 0,
            "volume": draft["volume"],
            "duration": draft["duration"],
            "devices": draft["devices"],
        }
        owner = {"telegram_id": f"reseller{user_id}"}

        result = pasarguard_create_service(
            panel=panel,
            telegram_user=owner,
            plan=fake_plan,
            desired_username=final_username
        )

        kb_back = types.InlineKeyboardMarkup()
        kb_back.add(types.InlineKeyboardButton("🔙 بازگشت به استخر", callback_data=f"respool:{pool_id}"))

        if not result.get("success"):
            render(
                chat_id,
                f"❌ ساخت سرویس ناموفق بود.\n\n<code>{result.get('error', 'نامشخص')}</code>",
                kb_back, call.message.message_id
            )
            return

        expires_at = (datetime.utcnow() + timedelta(days=draft["duration"])).strftime("%Y-%m-%d %H:%M:%S")
        link = result.get("config", "")
        created_username = result.get("username", final_username)

        db_execute("""
        INSERT INTO services
        (user_id, plan_id, panel_id, username, config, qr,
         volume, used_volume, duration, devices,
         expires_at, status, reseller_id, is_unlimited,
         created_at, updated_at)
        VALUES (?, NULL, ?, ?, ?, '', ?, 0, ?, ?, ?, 'active', ?, 0, ?, ?)
        """, (
            user_id, pool["panel_id"], created_username,
            link, draft["volume"], draft["duration"], draft["devices"],
            expires_at, user_id, now(), now()
        ))

        # صفحه‌ی «در حال ساخت» پاک میشه و تحویل سرویس تو «یک پیام» میاد:
        # QR کد بالا، و زیرش مشخصات سرویس + لینک اشتراک.
        # این پیام عمداً ثبت/پاک نمیشه تا نماینده لینک رو از دست نده.
        cc.drop_screen(chat_id)
        cc.safe_delete(chat_id, call.message.message_id)

        caption = (
            "🎉 <b>سرویس مشتری ساخته شد!</b>\n\n"
            f"👤 نام کاربری: <code>{_esc(str(created_username))}</code>\n"
            f"📊 حجم: {_fmt_gb(draft['volume'])} گیگ\n"
            f"⏳ مدت: {draft['duration']} روز\n"
            f"📱 دستگاه: {draft['devices']}\n\n"
            "🔗 لینک اشتراک (این رو به مشتریت بده):\n"
            f"<code>{_esc(link) if link else '---'}</code>"
        )
        kb_done = types.InlineKeyboardMarkup()
        kb_done.add(types.InlineKeyboardButton("🔙 بازگشت به استخر", callback_data=f"respool:{pool_id}"))
        kb_done.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))

        _send_qr_message(chat_id, link, caption, kb_done)
    except Exception as e:
        _report_error(call, "ساخت سرویس", e)


# ============================================================
# MY CUSTOMERS  (از منو برداشته شده، ولی دکمه‌های «بازگشت» قدیمی
# هنوز به اینجا برمی‌گردن؛ پس هندلرها نگه داشته شدن)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "res_customers")
def res_customers(call):
    bot.answer_callback_query(call.id)
    user_id = internal_user_id(call.from_user.id)

    services = db_execute("""
    SELECT * FROM services
    WHERE reseller_id=?
    ORDER BY id DESC
    LIMIT 50
    """, (user_id,), fetchall=True) or []

    kb = types.InlineKeyboardMarkup()

    if not services:
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))
        render(call.message.chat.id, "📭 هنوز برای هیچ مشتری‌ای سرویس نساختی.", kb, call.message.message_id)
        return

    for svc in services:
        icon = "🟢" if svc["status"] == "active" else "🔴"
        kb.add(types.InlineKeyboardButton(f"{icon} {svc['username']}", callback_data=f"rescust:{svc['id']}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))

    render(call.message.chat.id, "👥 <b>کاربران من</b>\n\nروی هرکدوم بزن:", kb, call.message.message_id)


def _days_left(expires_at):
    if not expires_at:
        return None
    try:
        expire_dt = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S")
        return (expire_dt - datetime.utcnow()).days
    except Exception:
        return None


def _render_customer_detail(chat_id, service_id, owner_user_id, message_id=None,
                            back_cb="res_customers", note=None):
    svc = db_execute(
        "SELECT * FROM services WHERE id=? AND reseller_id=?",
        (service_id, owner_user_id), fetchone=True
    )
    if not svc:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=back_cb))
        render(chat_id, "❌ این سرویس دیگه وجود نداره.", kb, message_id)
        return

    used = svc["used_volume"] or 0
    total = svc["volume"] or 0
    remaining = max(0, total - used)

    days_left = _days_left(svc["expires_at"])
    if days_left is None:
        days_text = "نامشخص"
    elif days_left < 0:
        days_text = "منقضی شده ❗️"
    else:
        days_text = f"{days_left} روز"

    if svc["status"] != "active":
        status_label = "🔴 غیرفعال"
    elif days_left is not None and days_left < 0:
        status_label = "🟠 منقضی‌شده (نیاز به تمدید)"
    else:
        status_label = "🟢 فعال"

    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("🔄 تمدید", callback_data=f"resren:{service_id}:{back_cb}"),
        types.InlineKeyboardButton("➕ افزایش حجم", callback_data=f"resvol:{service_id}:{back_cb}"),
    )
    kb.row(
        types.InlineKeyboardButton("🔄 بروزرسانی مصرف", callback_data=f"rescustrefresh:{service_id}:{back_cb}"),
        types.InlineKeyboardButton("📱 QR کد", callback_data=f"resqr:{service_id}"),
    )
    if svc["status"] == "active":
        kb.add(types.InlineKeyboardButton("⏸ غیرفعال کردن دستی", callback_data=f"respause:{service_id}:{back_cb}"))
    else:
        kb.add(types.InlineKeyboardButton("▶️ فعال کردن دوباره", callback_data=f"resresume:{service_id}:{back_cb}"))
    kb.add(types.InlineKeyboardButton("🗑 حذف سرویس", callback_data=f"resdel_ask:{service_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به لیست", callback_data=back_cb))

    text = (
        f"👤 <b>{svc['username']}</b>\n\n"
        f"وضعیت: {status_label}\n"
        f"⏳ زمان باقی‌مانده: {days_text}\n"
        f"📱 دستگاه مجاز: {svc['devices']}\n\n"
        f"📊 <b>حجم مصرفی</b>\n"
        f"{_progress_bar(used, total)}\n"
        f"مصرف‌شده: {_fmt_gb(used)} GB از {_fmt_gb(total)} GB\n"
        f"باقیمونده: {_fmt_gb(remaining)} GB\n\n"
        f"🔗 لینک اشتراک:\n<code>{svc['config'] or '---'}</code>"
    )
    if note:
        text += f"\n\n{note}"
    render(chat_id, text, kb, message_id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("rescust:"))
def rescust_detail(call):
    try:
        parts = call.data.split(":", 2)
        service_id = int(parts[1])
        back_cb = parts[2] if len(parts) > 2 else "res_customers"
        user_id = internal_user_id(call.from_user.id)
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        _render_customer_detail(call.message.chat.id, service_id, user_id, call.message.message_id, back_cb)
    except Exception as e:
        _report_error(call, "جزئیات مشتری", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resqr:"))
def res_qr(call):
    service_id = int(call.data.split(":")[1])
    user_id = internal_user_id(call.from_user.id)
    svc = db_execute(
        "SELECT * FROM services WHERE id=? AND reseller_id=?",
        (service_id, user_id), fetchone=True
    )
    if not svc or not svc["config"]:
        bot.answer_callback_query(call.id, "لینکی برای این سرویس ثبت نشده.", show_alert=True)
        return
    bot.answer_callback_query(call.id)
    _send_qr(call.message.chat.id, svc["config"], svc["username"])


@bot.callback_query_handler(func=lambda call: call.data.startswith("rescustrefresh:"))
def rescust_refresh(call):
    try:
        _, service_id, back_cb = call.data.split(":", 2)
        service_id = int(service_id)
        user_id = internal_user_id(call.from_user.id)

        svc = db_execute(
            "SELECT id FROM services WHERE id=? AND reseller_id=?",
            (service_id, user_id), fetchone=True
        )
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال بروزرسانی...")
        try:
            reseller_billing.refresh_service(service_id)
        except Exception:
            traceback.print_exc()
        _render_customer_detail(call.message.chat.id, service_id, user_id, call.message.message_id, back_cb)
    except Exception as e:
        _report_error(call, "بروزرسانی مشتری", e)


def _svc_panel(svc):
    if not svc["panel_id"]:
        return None
    return db_execute("SELECT * FROM panels WHERE id=?", (svc["panel_id"],), fetchone=True)


def _split_cb(data):
    """callback به شکل  action:service_id[:back_cb]"""
    parts = data.split(":", 2)
    service_id = int(parts[1])
    back_cb = parts[2] if len(parts) > 2 else "res_customers"
    return service_id, back_cb


@bot.callback_query_handler(func=lambda call: call.data.startswith("respause:"))
def respause(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        user_id = internal_user_id(call.from_user.id)
        svc = db_execute("SELECT * FROM services WHERE id=? AND reseller_id=?", (service_id, user_id), fetchone=True)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        panel = _svc_panel(svc)
        if panel and svc["username"]:
            result = pasarguard_set_status(panel, svc["username"], enabled=False)
            if not result.get("success"):
                bot.answer_callback_query(call.id, f"خطای پنل: {result.get('error')}", show_alert=True)
                return

        db_execute("UPDATE services SET status='disabled', updated_at=? WHERE id=?", (now(), service_id))
        bot.answer_callback_query(call.id, "⏸ غیرفعال شد.")
        _render_customer_detail(call.message.chat.id, service_id, user_id, call.message.message_id, back_cb)
    except Exception as e:
        _report_error(call, "غیرفعال کردن", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resresume:"))
def resresume(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        user_id = internal_user_id(call.from_user.id)
        svc = db_execute("SELECT * FROM services WHERE id=? AND reseller_id=?", (service_id, user_id), fetchone=True)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        pool = db_execute(
            "SELECT * FROM reseller_panels WHERE user_id=? AND panel_id=?",
            (user_id, svc["panel_id"]), fetchone=True
        )
        if not pool or (pool["balance"] or 0) <= 0:
            bot.answer_callback_query(call.id, "❌ استخر این پنل موجودی نداره، اول شارژ کن.", show_alert=True)
            return

        panel = _svc_panel(svc)
        if panel and svc["username"]:
            result = pasarguard_set_status(panel, svc["username"], enabled=True)
            if not result.get("success"):
                bot.answer_callback_query(call.id, f"خطا: {result.get('error')}", show_alert=True)
                return

        db_execute("UPDATE services SET status='active', updated_at=? WHERE id=?", (now(), service_id))
        db_execute("UPDATE reseller_panels SET active=1 WHERE id=?", (pool["id"],))
        bot.answer_callback_query(call.id, "▶️ دوباره فعال شد.")
        _render_customer_detail(call.message.chat.id, service_id, user_id, call.message.message_id, back_cb)
    except Exception as e:
        _report_error(call, "فعال کردن", e)


# ============================================================
# CUSTOMER RENEW  (تمدید مشتری = اضافه کردن روز)
# ============================================================

RENEW_DAY_PRESETS = (30, 60, 90)
VOLUME_PRESETS = (10, 20, 50, 100)


def _split_cb3(data):
    """callback به شکل  action:service_id:value[:back_cb]"""
    parts = data.split(":", 3)
    service_id = int(parts[1])
    value = parts[2]
    back_cb = parts[3] if len(parts) > 3 else "res_customers"
    return service_id, value, back_cb


def _owned_customer(service_id, telegram_id):
    user_id = internal_user_id(telegram_id)
    svc = db_execute(
        "SELECT * FROM services WHERE id=? AND reseller_id=?",
        (service_id, user_id), fetchone=True
    )
    return user_id, svc


def _customer_pool(svc):
    return db_execute(
        "SELECT * FROM reseller_panels WHERE user_id=? AND panel_id=?",
        (svc["reseller_id"], svc["panel_id"]), fetchone=True
    )


def _show(chat_id, text, kb, message_id=None):
    """اگه message_id داریم همون پیام رو ادیت می‌کنه، وگرنه صفحه‌ی فعلی."""
    if message_id:
        render(chat_id, text, kb, message_id)
    else:
        _edit_screen(chat_id, text, kb)


def _renew_menu(chat_id, svc, back_cb, message_id=None):
    sid = svc["id"]
    pool = _customer_pool(svc)
    balance = (pool["balance"] or 0) if pool else 0

    days_left = _days_left(svc["expires_at"])
    if days_left is None:
        days_text = "نامشخص"
    elif days_left < 0:
        days_text = "منقضی شده ❗️"
    else:
        days_text = f"{days_left} روز"

    kb = types.InlineKeyboardMarkup()
    kb.row(*[
        types.InlineKeyboardButton(f"{d} روز", callback_data=f"resrenc:{sid}:{d}:{back_cb}")
        for d in RENEW_DAY_PRESETS
    ])
    kb.add(types.InlineKeyboardButton("✍️ مدت دلخواه", callback_data=f"resrenx:{sid}:{back_cb}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"rescust:{sid}:{back_cb}"))

    _show(
        chat_id,
        f"🔄 <b>تمدید {svc['username']}</b>\n"
        f"{LINE}\n"
        f"⏳ زمان باقی‌مانده: {days_text}\n"
        f"💎 موجودی پنل: {_fmt_gb(balance)} گیگ\n"
        f"{LINE}\n"
        "👇 مدت تمدید رو انتخاب کن\n"
        "ℹ️ تمدید فقط زمان اضافه می‌کنه؛ برای حجم از «➕ افزایش حجم» استفاده کن.",
        kb, message_id
    )


def _renew_confirm(chat_id, svc, days, back_cb, message_id=None):
    sid = svc["id"]
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ تأیید", callback_data=f"resrenok:{sid}:{days}:{back_cb}"),
        types.InlineKeyboardButton("❌ انصراف", callback_data=f"resren:{sid}:{back_cb}"),
    )
    _show(
        chat_id,
        "🔄 <b>تأیید تمدید</b>\n"
        f"{LINE}\n"
        f"👤 مشتری: <code>{_esc(str(svc['username']))}</code>\n"
        f"⏳ مدت: <b>{days} روز</b>\n"
        f"{LINE}\n"
        "اگه سرویس هنوز اعتبار داره، روزها به تاریخ انقضای فعلی اضافه میشه؛ "
        "اگه منقضی شده، از امروز حساب میشه.\n\n"
        "تأیید می‌کنی؟",
        kb, message_id
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("resren:"))
def resren_start(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        _renew_menu(call.message.chat.id, svc, back_cb, call.message.message_id)
    except Exception as e:
        _report_error(call, "تمدید مشتری", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resrenc:"))
def resren_preset(call):
    try:
        service_id, value, back_cb = _split_cb3(call.data)
        days = int(value)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc or days <= 0 or days > 3650:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        _renew_confirm(call.message.chat.id, svc, days, back_cb, call.message.message_id)
    except Exception as e:
        _report_error(call, "تمدید مشتری", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resrenx:"))
def resren_custom_ask(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)

        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resren:{service_id}:{back_cb}"))
        render(
            call.message.chat.id,
            "✍️ مدت تمدید رو به روز بفرست (فقط عدد، ۱ تا ۳۶۵۰):",
            kb, call.message.message_id
        )
        bot.register_next_step_handler_by_chat_id(
            call.message.chat.id, resren_custom_got, service_id, back_cb
        )
    except Exception as e:
        _report_error(call, "تمدید مشتری", e)


def resren_custom_got(message, service_id, back_cb):
    chat_id = message.chat.id
    cc.drop(message)

    _, svc = _owned_customer(service_id, message.from_user.id)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resren:{service_id}:{back_cb}"))

    if not svc:
        _edit_screen(chat_id, "❌ این سرویس دیگه وجود نداره.", kb)
        return

    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0 or int(text) > 3650:
        _edit_screen(chat_id, "❌ فقط عدد روز (بین ۱ تا ۳۶۵۰) بفرست:", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resren_custom_got, service_id, back_cb)
        return

    _renew_confirm(chat_id, svc, int(text), back_cb)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resrenok:"))
def resren_do(call):
    try:
        service_id, value, back_cb = _split_cb3(call.data)
        days = int(value)
        user_id, svc = _owned_customer(service_id, call.from_user.id)
        chat_id, message_id = call.message.chat.id, call.message.message_id

        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        # callback_data قابل دست‌کاریه؛ دوباره چک می‌کنیم
        if days <= 0 or days > 3650:
            bot.answer_callback_query(call.id, "مدت نامعتبر.", show_alert=True)
            return

        pool = _customer_pool(svc)
        if not pool or (pool["balance"] or 0) <= 0:
            bot.answer_callback_query(
                call.id, "❌ موجودی این پنل تموم شده، اول شارژش کن.", show_alert=True
            )
            return

        panel = _svc_panel(svc)
        if not panel or not svc["username"]:
            bot.answer_callback_query(call.id, "❌ اطلاعات پنل این سرویس ناقصه.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال تمدید...")
        bot.clear_step_handler_by_chat_id(chat_id)

        result = pasarguard_apply_renewal(panel, svc["username"], 0, days)
        if not result.get("success"):
            _render_customer_detail(
                chat_id, service_id, user_id, message_id, back_cb,
                note=f"❌ تمدید روی پنل ناموفق بود:\n<code>{_esc(str(result.get('error')))}</code>"
            )
            return

        new_total = round(result["data_limit_gb"], 2)
        new_expiry = datetime.utcfromtimestamp(result["expire"]).strftime("%Y-%m-%d %H:%M:%S")

        db_execute("""
        UPDATE services
        SET volume=?, expires_at=?, duration=COALESCE(duration, 0) + ?,
            status='active', updated_at=?
        WHERE id=?
        """, (new_total, new_expiry, days, now(), service_id))

        _render_customer_detail(
            chat_id, service_id, user_id, message_id, back_cb,
            note=f"✅ تمدید انجام شد: {days} روز اضافه شد.\n📅 انقضای جدید: <code>{new_expiry}</code>"
        )
    except Exception as e:
        _report_error(call, "تمدید مشتری", e)


# ============================================================
# CUSTOMER ADD VOLUME  (افزایش حجم مشتری = اضافه کردن گیگ)
# ============================================================

def _volume_menu(chat_id, svc, back_cb, message_id=None):
    sid = svc["id"]
    pool = _customer_pool(svc)
    balance = (pool["balance"] or 0) if pool else 0

    used = svc["used_volume"] or 0
    total = svc["volume"] or 0
    remaining = max(0, total - used)

    kb = types.InlineKeyboardMarkup()
    kb.row(*[
        types.InlineKeyboardButton(f"{v} گیگ", callback_data=f"resvolc:{sid}:{v}:{back_cb}")
        for v in VOLUME_PRESETS
    ])
    kb.add(types.InlineKeyboardButton("✍️ حجم دلخواه", callback_data=f"resvolx:{sid}:{back_cb}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"rescust:{sid}:{back_cb}"))

    _show(
        chat_id,
        f"➕ <b>افزایش حجم {svc['username']}</b>\n"
        f"{LINE}\n"
        f"📊 حجم باقی‌مانده مشتری: {_fmt_gb(remaining)} گیگ\n"
        f"💎 موجودی پنل: {_fmt_gb(balance)} گیگ\n"
        f"{LINE}\n"
        "👇 مقدار حجم اضافه رو انتخاب کن",
        kb, message_id
    )


def _volume_confirm(chat_id, svc, volume, back_cb, message_id=None):
    sid = svc["id"]
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ تأیید", callback_data=f"resvolok:{sid}:{volume:g}:{back_cb}"),
        types.InlineKeyboardButton("❌ انصراف", callback_data=f"resvol:{sid}:{back_cb}"),
    )
    _show(
        chat_id,
        "➕ <b>تأیید افزایش حجم</b>\n"
        f"{LINE}\n"
        f"👤 مشتری: <code>{_esc(str(svc['username']))}</code>\n"
        f"📦 حجم اضافه: <b>{_fmt_gb(volume)} گیگ</b>\n"
        f"{LINE}\n"
        "تاریخ انقضا تغییر نمی‌کنه، و مصرف واقعی مشتری مثل قبل از موجودی پنلت کم میشه.\n\n"
        "تأیید می‌کنی؟",
        kb, message_id
    )


def _parse_volume(value):
    try:
        volume = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(volume) or volume <= 0 or volume > 100000:
        return None
    return volume


@bot.callback_query_handler(func=lambda call: call.data.startswith("resvol:"))
def resvol_start(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        _volume_menu(call.message.chat.id, svc, back_cb, call.message.message_id)
    except Exception as e:
        _report_error(call, "افزایش حجم مشتری", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resvolc:"))
def resvol_preset(call):
    try:
        service_id, value, back_cb = _split_cb3(call.data)
        volume = _parse_volume(value)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc or volume is None:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)
        _volume_confirm(call.message.chat.id, svc, volume, back_cb, call.message.message_id)
    except Exception as e:
        _report_error(call, "افزایش حجم مشتری", e)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resvolx:"))
def resvol_custom_ask(call):
    try:
        service_id, back_cb = _split_cb(call.data)
        _, svc = _owned_customer(service_id, call.from_user.id)
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return
        bot.answer_callback_query(call.id)

        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resvol:{service_id}:{back_cb}"))
        render(
            call.message.chat.id,
            "✍️ چند گیگ اضافه کنم؟ (فقط عدد)",
            kb, call.message.message_id
        )
        bot.register_next_step_handler_by_chat_id(
            call.message.chat.id, resvol_custom_got, service_id, back_cb
        )
    except Exception as e:
        _report_error(call, "افزایش حجم مشتری", e)


def resvol_custom_got(message, service_id, back_cb):
    chat_id = message.chat.id
    cc.drop(message)

    _, svc = _owned_customer(service_id, message.from_user.id)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"resvol:{service_id}:{back_cb}"))

    if not svc:
        _edit_screen(chat_id, "❌ این سرویس دیگه وجود نداره.", kb)
        return

    volume = _parse_volume((message.text or "").strip().replace(",", "."))
    if volume is None:
        _edit_screen(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, resvol_custom_got, service_id, back_cb)
        return

    _volume_confirm(chat_id, svc, volume, back_cb)


@bot.callback_query_handler(func=lambda call: call.data.startswith("resvolok:"))
def resvol_do(call):
    try:
        service_id, value, back_cb = _split_cb3(call.data)
        volume = _parse_volume(value)
        user_id, svc = _owned_customer(service_id, call.from_user.id)
        chat_id, message_id = call.message.chat.id, call.message.message_id

        if not svc or volume is None:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        pool = _customer_pool(svc)
        balance = (pool["balance"] or 0) if pool else 0
        if balance <= 0:
            bot.answer_callback_query(
                call.id, "❌ موجودی این پنل تموم شده، اول شارژش کن.", show_alert=True
            )
            return
        if volume > balance:
            bot.answer_callback_query(
                call.id,
                f"❌ حجم اضافه نمی‌تونه از موجودی پنل ({_fmt_gb(balance)} گیگ) بیشتر باشه.",
                show_alert=True
            )
            return

        panel = _svc_panel(svc)
        if not panel or not svc["username"]:
            bot.answer_callback_query(call.id, "❌ اطلاعات پنل این سرویس ناقصه.", show_alert=True)
            return

        bot.answer_callback_query(call.id, "⏳ در حال افزایش حجم...")
        bot.clear_step_handler_by_chat_id(chat_id)

        result = pasarguard_apply_volume_increase(panel, svc["username"], volume)
        if not result.get("success"):
            _render_customer_detail(
                chat_id, service_id, user_id, message_id, back_cb,
                note=f"❌ افزایش حجم روی پنل ناموفق بود:\n<code>{_esc(str(result.get('error')))}</code>"
            )
            return

        new_total = round(result["data_limit_gb"], 2)
        db_execute(
            "UPDATE services SET volume=?, updated_at=? WHERE id=?",
            (new_total, now(), service_id)
        )

        _render_customer_detail(
            chat_id, service_id, user_id, message_id, back_cb,
            note=f"✅ افزایش حجم انجام شد: {_fmt_gb(volume)} گیگ اضافه شد."
        )
    except Exception as e:
        _report_error(call, "افزایش حجم مشتری", e)


# ============================================================
# DELETE CUSTOMER
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("resdel_ask:"))
def resdel_ask(call):
    service_id = int(call.data.split(":")[1])
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ بله، حذف کن", callback_data=f"resdel_go:{service_id}"),
        types.InlineKeyboardButton("❌ انصراف", callback_data=f"rescust:{service_id}"),
    )
    bot.answer_callback_query(call.id)
    render(
        call.message.chat.id,
        "⚠️ مطمئنی می‌خوای این سرویس رو حذف کنی؟ لینک اشتراکش از کار میفته.",
        kb, call.message.message_id
    )


@bot.callback_query_handler(
    func=lambda call: call.data.startswith(("resdel_go:", "resdel_force:"))
)
def resdel_go(call):
    try:
        force = call.data.startswith("resdel_force:")
        service_id = int(call.data.split(":")[1])
        user_id = internal_user_id(call.from_user.id)
        svc = db_execute(
            "SELECT * FROM services WHERE id=? AND reseller_id=?",
            (service_id, user_id), fetchone=True
        )
        if not svc:
            bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
            return

        kb = types.InlineKeyboardMarkup()
        panel = _svc_panel(svc)

        if panel and svc["username"] and not force:
            try:
                result = pasarguard_delete_service(panel, svc["username"])
            except Exception as e:
                result = {"success": False, "error": str(e)}

            # اگه روی پنل نبود (قبلاً حذف شده) مشکلی نیست و ادامه میدیم.
            # فقط اگه خطای واقعیِ پنل بود، گزینه‌ی حذف اجباری نشون میدیم.
            if not result.get("success") and not _is_not_found(result):
                bot.answer_callback_query(call.id, "خطا", show_alert=False)
                kb.add(types.InlineKeyboardButton(
                    "🧹 حذف اجباری (فقط از ربات)",
                    callback_data=f"resdel_force:{service_id}"
                ))
                kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"rescust:{service_id}"))
                render(
                    call.message.chat.id,
                    "❌ حذف از پنل انجام نشد.\n\n"
                    f"<code>{_esc(str(result.get('error')))}</code>\n\n"
                    "اگه مطمئنی سرویس روی پنل نیست یا دیگه لازمش نداری، "
                    "می‌تونی فقط از ربات حذفش کنی.",
                    kb, call.message.message_id
                )
                return

        db_execute("DELETE FROM services WHERE id=?", (service_id,))
        bot.answer_callback_query(call.id, "🗑 حذف شد.")

        kb.add(types.InlineKeyboardButton("🔙 بازگشت به پنل‌ها", callback_data="res_pools"))
        render(call.message.chat.id, "✅ سرویس حذف شد.", kb, call.message.message_id)
    except Exception as e:
        _report_error(call, "حذف سرویس", e)


# ============================================================
# STATS  (از منو برداشته شده؛ هندلر برای دکمه‌های قدیمی نگه داشته شد)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "res_stats")
def res_stats(call):
    bot.answer_callback_query(call.id)
    user_id = internal_user_id(call.from_user.id)

    pools = db_execute("SELECT * FROM reseller_panels WHERE user_id=?", (user_id,), fetchall=True) or []
    total_remaining = sum((p["balance"] or 0) for p in pools)
    total_purchased = sum((p["total_purchased"] or 0) for p in pools)

    customers_count = db_execute(
        "SELECT COUNT(*) c FROM services WHERE reseller_id=?",
        (user_id,), fetchone=True
    )["c"]
    active_count = db_execute(
        "SELECT COUNT(*) c FROM services WHERE reseller_id=? AND status='active'",
        (user_id,), fetchone=True
    )["c"]

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="res_menu"))

    render(
        call.message.chat.id,
        "📈 <b>آمار نمایندگی من</b>\n\n"
        f"📦 مجموع حجم خریداری‌شده: {_fmt_gb(total_purchased)} گیگ\n"
        f"📊 مجموع باقیمونده: {_fmt_gb(total_remaining)} گیگ\n"
        f"👥 تعداد مشتری‌ها: {customers_count}\n"
        f"🟢 مشتری‌های فعال: {active_count}",
        kb,
        call.message.message_id
    )
