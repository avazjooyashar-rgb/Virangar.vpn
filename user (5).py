from core import dc_ask_then, dc_record
from core import with_discount, dc_price, dc_link
# ==================== حالت تعمیرات (باید اولین هندلرها باشد) ====================
from config import bot
from core import get_setting, is_admin


def _maintenance_on(user_id):
    return get_setting("maintenance_mode", "0") == "1" and not is_admin(user_id)


@bot.message_handler(content_types=["text", "photo", "document"],
                     func=lambda m: _maintenance_on(m.from_user.id))
def maintenance_message(message):
    bot.send_message(message.chat.id, "🛠 ربات در حال بروزرسانی است. کمی بعد دوباره امتحان کنید.")


@bot.callback_query_handler(func=lambda c: _maintenance_on(c.from_user.id))
def maintenance_callback(call):
    bot.answer_callback_query(call.id, "🛠 ربات در حال بروزرسانی است.", show_alert=True)


# ==================== force_join ====================
# ============================================================
# force_join.py
# منطق عضویت اجباری در کانال + دستور /start
# ============================================================

import copy
import logging

from config import bot, BOT_NAME
from core import get_setting
from core import ensure_user, is_superadmin
from core import user_keyboard, force_join_markup
import core as cc


# بخش‌هایی که ادمین می‌تونه از پیام همگانی «میان‌بر» بهشون بسازه.
# متن‌ها باید دقیقاً مثل دکمه‌های user_keyboard باشن.
MENU_SHORTCUTS = [
    "🛒 خرید VPN",
    "🔐 سرویس‌های من",
    "🎁 تست رایگان",
    "👛 کیف پول",
    "📜 تراکنش‌های من",
    "💼 پنل نمایندگی",
    "🎧 پشتیبانی",
    "📖 راهنما",
]


DEFAULT_FORCE_JOIN_MESSAGE = (
    "🚀 <b>فقط یه قدم تا شروع فاصله داری!</b>\n\n"
    "برای استفاده از امکانات ربات، اول عضو کانال ما شو؛ "
    "اونجا خبرای داغ، تخفیف‌های ویژه و آپدیت‌های جدید منتظرتن 🎁\n\n"
    "بعد از عضویت، دکمه‌ی «بررسی عضویت» رو بزن 👇"
)


def force_join_ok(user_id):
    enabled = get_setting("force_join_enabled", "0") == "1"

    if not enabled:
        return True

    channel = get_setting("force_join_channel", "").strip()

    if not channel:
        return True

    try:
        member = bot.get_chat_member(channel, user_id)

        return member.status in (
            "member",
            "administrator",
            "creator"
        )

    except Exception as e:
        logging.warning("Force join check: %s", e)
        return False


def _force_join_message_text():
    text = get_setting("force_join_message_text", "").strip()
    return text or DEFAULT_FORCE_JOIN_MESSAGE


def _send_start(chat_id, from_user):
    user = ensure_user(from_user)

    if user["is_blocked"]:
        cc.show(chat_id, "⛔ حساب شما مسدود شده است.")
        return

    if not force_join_ok(from_user.id):
        cc.show(
            chat_id,
            _force_join_message_text(),
            reply_markup=force_join_markup(),
            parse_mode="HTML"
        )
        return

    text = (
        f"🔥 <b>{BOT_NAME}</b>\n\n"
        "به ربات خوش آمدید ❤️\n\n"
        "از منوی زیر سرویس موردنظر خود را انتخاب کنید."
    )
    custom = get_setting("welcome_text", "")
    if custom:
        text = html.escape(custom)

    cc.show(
        chat_id,
        text,
        reply_markup=user_keyboard(
            is_super_admin=is_superadmin(from_user.id)
        )
    )


@bot.message_handler(commands=["start"])
def start(message):
    # اگه از یه مرحله‌ی نیمه‌کاره‌ی پنل ادمین (broadcast/force-join) هندلری
    # روی این چت رجیستر مونده باشه، پاکش می‌کنیم تا جلوی /start رو نگیره.
    bot.clear_step_handler_by_chat_id(message.chat.id)

    # ثبت دعوت (لینک ref_...) — حتماً قبل از ensure_user، چون فقط
    # کاربرِ کاملاً جدید (که هنوز در جدول users نیست) معتبر حساب می‌شود.
    try:
        pass  # همین فایل
        capture_referral(message)
    except Exception:
        logging.exception("capture_referral failed")

    cc.drop(message)  # خود /start کاربر هم پاک بشه تا چت تمیز بمونه
    _send_start(message.chat.id, message.from_user)


# دکمه‌ی «استارت» داخل پیام‌های همگانی: همون کار /start رو مستقیم تو همون چت انجام میده
@bot.callback_query_handler(func=lambda call: call.data == "go_start")
def go_start(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    cc.safe_delete(call.message.chat.id, call.message.message_id)  # پیام همگانی پاک بشه
    _send_start(call.message.chat.id, call.from_user)


# میان‌بر به بخش‌های ربات (مثلاً خرید VPN) از داخل پیام همگانی:
# مثل این میشه که کاربر خودش دکمه‌ی همون بخش رو از منوی پایین زده باشه.
@bot.callback_query_handler(func=lambda call: call.data.startswith("go_menu:"))
def go_menu(call):
    bot.answer_callback_query(call.id)

    try:
        label = MENU_SHORTCUTS[int(call.data.split(":", 1)[1])]
    except Exception:
        return

    chat_id = call.message.chat.id
    user = ensure_user(call.from_user)

    if user["is_blocked"]:
        cc.show(chat_id, "⛔ حساب شما مسدود شده است.")
        return

    if not force_join_ok(call.from_user.id):
        cc.show(
            chat_id,
            _force_join_message_text(),
            reply_markup=force_join_markup(),
            parse_mode="HTML"
        )
        cc.safe_delete(chat_id, call.message.message_id)
        return

    bot.clear_step_handler_by_chat_id(chat_id)

    # صفحه‌ای که این دکمه روشه (چه پیام همگانی، چه مثلاً صفحه‌ی «سرویسی ندارید»)
    # همین الان و قطعی پاک میشه، نه با تأخیر، تا ردی ازش تو ردیابی چت نمونه.
    cc.drop_screen(chat_id)
    cc.safe_delete(chat_id, call.message.message_id)

    fake = copy.copy(call.message)
    fake.from_user = call.from_user
    fake.text = label
    bot.process_new_messages([fake])


@bot.callback_query_handler(func=lambda call: call.data == "check_join")
def check_join(call):
    if force_join_ok(call.from_user.id):
        bot.answer_callback_query(
            call.id,
            "🎉 عضویت تأیید شد!"
        )

        cc.safe_delete(call.message.chat.id, call.message.message_id)
        cc.show(
            call.message.chat.id,
            "✅ خوش اومدی! حالا می‌تونی از همه‌ی امکانات ربات استفاده کنی 🚀",
            reply_markup=user_keyboard(
                is_super_admin=is_superadmin(call.from_user.id)
            )
        )
    else:
        bot.answer_callback_query(
            call.id,
            "❌ هنوز عضو کانال نشدی. اول عضو شو، بعد دوباره بزن.",
            show_alert=True
        )


# ماژول رفرال (ثبت هندلرهای /myref و تأیید جایزه + job بررسی).
# در انتها ایمپورت می‌شود تا ایمپورت دایره‌ای پیش نیاید و اگر مشکلی داشت
# ربات اصلی از کار نیفتد.


# ==================== handlers_trial ====================
# ============================================================
# handlers_trial.py
# تست رایگان برای کاربران عادی + پنل مدیریت کامل برای ادمین
# نسخه‌ی مقاوم: هر هندلر با try/except محافظت شده تا کرش نکنه
# ============================================================

import re
import logging
from datetime import date

from telebot import types

from core import user_keyboard

from config import bot
from core import db_execute, get_setting, set_setting, now
from core import get_user, is_admin, is_superadmin
from core import pasarguard_create_service
from core import create_local_service
import core as cc


logger__handlers_trial = logging.getLogger(__name__)

USERNAME_PREFIX__handlers_trial = "virangarvpn"          # نمایش به کاربر: virangarvpn.ali
NAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{2,20}$")

GENERIC_ERROR_MESSAGE = "❌ خطایی رخ داد، لطفاً دوباره تلاش کن."


def _dead_end_markup():
    """
    فقط برای موقعی که داریم پیامِ inline (دکمه‌دار) رو ادیت می‌کنیم
    (که نمیشه کیبورد پایین رو بهش وصل کرد) استفاده میشه.
    """
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🛒 خرید سرویس", callback_data="buy_back_home"))
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


# ============================================================
# HELPERS
# ============================================================

def count_user_trials(user_id):
    """
    تعداد تست‌های رایگانی که این کاربر تا الان گرفته را از جدول
    مستقل trial_usage می‌شمارد، نه از جدول services.
    دلیل: اگر کاربر بعداً سرویس تست را حذف کند، رکورد آن از
    services پاک می‌شود ولی نباید بتواند دوباره تست رایگان بگیرد.
    trial_usage هیچ‌وقت با حذف سرویس پاک نمی‌شود.
    """
    try:
        row = db_execute("""
        SELECT COUNT(*) c FROM trial_usage
        WHERE user_id=?
        """, (user_id,), fetchone=True)

        return row["c"] if row else 0
    except Exception:
        logger__handlers_trial.exception("count_user_trials failed")
        # در صورت خطا، برای احتیاط فرض می‌کنیم سقف استفاده شده تا
        # جلوی سوءاستفاده احتمالی گرفته شود
        return 999999


def record_trial_usage(user_id, service_id=None):
    """
    ثبت دائمی این‌که این کاربر یک تست رایگان گرفته است. این رکورد
    حتی اگر سرویس بعداً حذف شود، باقی می‌ماند.
    """
    try:
        db_execute("""
        INSERT INTO trial_usage (user_id, service_id, created_at)
        VALUES (?, ?, ?)
        """, (user_id, service_id, now()))
    except Exception:
        logger__handlers_trial.exception("record_trial_usage failed")


def username_taken(final_username):
    """
    final_username همان چیزی است که واقعاً روی پنل/دیتابیس ذخیره
    می‌شود (پس از تبدیل نقطه به آندرلاین توسط pasarguard_api).
    """
    try:
        row = db_execute("""
        SELECT id FROM services
        WHERE username=?
        LIMIT 1
        """, (final_username,), fetchone=True)

        return bool(row)
    except Exception:
        logger__handlers_trial.exception("username_taken failed")
        # برای احتیاط، در صورت خطا فرض می‌کنیم نام گرفته شده تا دوباره تلاش کند
        return True


def get_trial_panel():
    """
    اگر ادمین یک پنل مشخص برای تست رایگان انتخاب کرده باشد همان
    برگردانده می‌شود، وگرنه مثل قبل پنلی با کمترین assigned_sales
    به‌صورت خودکار انتخاب می‌شود.
    """
    try:
        panel_id = get_setting("trial_panel_id", "")

        if panel_id:
            panel = db_execute("""
            SELECT * FROM panels
            WHERE id=? AND active=1
            """, (panel_id,), fetchone=True)

            if panel:
                return panel

        return db_execute("""
        SELECT * FROM panels
        WHERE active=1
        ORDER BY assigned_sales ASC, id ASC
        LIMIT 1
        """, fetchone=True)
    except Exception:
        logger__handlers_trial.exception("get_trial_panel failed")
        return None


def get_today_trial_count():
    """
    تعداد تست‌های صادر شده در «امروز» را برمی‌گرداند.
    اگر تاریخ ذخیره‌شده با امروز فرق داشته باشد، یعنی روز عوض شده
    و شمارنده باید صفر در نظر گرفته شود (ریست خودکار روزانه).
    """
    try:
        saved_date = get_setting("trial_daily_date", "")
        today = str(date.today())

        if saved_date != today:
            return 0

        return int(get_setting("trial_daily_count", "0"))
    except Exception:
        logger__handlers_trial.exception("get_today_trial_count failed")
        return 0


def increment_today_trial_count():
    """
    یکی به شمارنده‌ی تست‌های امروز اضافه می‌کند.
    اگر روز عوض شده باشد، شمارنده از نو از ۱ شروع می‌شود.
    """
    try:
        today = str(date.today())
        current = get_today_trial_count()

        set_setting("trial_daily_date", today)
        set_setting("trial_daily_count", str(current + 1))
    except Exception:
        logger__handlers_trial.exception("increment_today_trial_count failed")


def daily_limit_reached():
    """
    بررسی می‌کند سقف روزانه (کل ربات) پر شده یا نه.
    مقدار ۰ برای trial_daily_limit یعنی «بدون محدودیت روزانه».
    """
    try:
        daily_limit = int(get_setting("trial_daily_limit", "0"))

        if daily_limit <= 0:
            return False

        return get_today_trial_count() >= daily_limit
    except Exception:
        logger__handlers_trial.exception("daily_limit_reached failed")
        return False


DAILY_LIMIT_MESSAGE = (
    "🎁 امروز اینقدر استقبال از تست رایگان خوب بود که سهمیه‌ی امروز تکمیل شد!\n\n"
    "✨ فردا با سهمیه‌ی جدید در خدمتتون هستیم.\n"
    "اگه عجله دارید، می‌تونید یکی از پلن‌های اشتراکی رو تهیه کنید."
)


def safe_answer_callback(call, text=None, show_alert=False):
    """جواب‌دادن امن به callback؛ اگر callback منقضی/تکراری باشد کرش نمی‌کند."""
    try:
        if text:
            bot.answer_callback_query(call.id, text, show_alert=show_alert)
        else:
            bot.answer_callback_query(call.id)
    except Exception:
        logger__handlers_trial.exception("safe_answer_callback failed")


def safe_edit_message(text, chat_id, message_id, reply_markup=None):
    """
    ویرایش امن پیام؛ اگر پیام حذف شده یا تغییری نکرده باشد، به‌جای
    ارسال یه پیام یتیمِ ردیابی‌نشده، از cc.show استفاده می‌کنیم تا
    ردیابیِ «صفحه‌ی فعلی» هم درست بمونه.
    """
    try:
        bot.edit_message_text(text, chat_id, message_id, reply_markup=reply_markup)
        return True
    except Exception:
        try:
            cc.show(chat_id, text, reply_markup=reply_markup)
        except Exception:
            logger__handlers_trial.exception("safe_edit_message fallback send failed")
        return False


# ============================================================
# USER FLOW — STEP 1: START
# ============================================================

@bot.message_handler(func=lambda m: m.text == "🎁 تست رایگان")
def free_trial(message):
    try:
        cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
        chat_id = message.chat.id
        user = get_user(message.from_user.id)

        if get_setting("trial_enabled", "1") != "1":
            cc.show(chat_id, "❌ تست رایگان غیرفعال است.", reply_markup=_dead_end_markup())
            return

        if daily_limit_reached():
            cc.show(chat_id, DAILY_LIMIT_MESSAGE, reply_markup=_dead_end_markup())
            return

        limit = int(get_setting("trial_limit", "1"))
        used = count_user_trials(user["id"])

        if used >= limit:
            cc.show(chat_id, "❌ شما قبلاً از تست رایگان استفاده کرده‌اید.", reply_markup=_dead_end_markup())
            return

        sent = cc.show(
            chat_id,
            "🎁 <b>تست رایگان</b>\n\n"
            "برای فعال‌سازی، اول یک نام دلخواه انتخاب کن (فقط حروف/عدد انگلیسی، بدون فاصله):\n\n"
            "مثال: <code>ali</code>"
        )
        bot.register_next_step_handler(sent, trial_get_name)

    except Exception:
        logger__handlers_trial.exception("free_trial handler crashed")
        try:
            cc.show(message.chat.id, GENERIC_ERROR_MESSAGE)
        except Exception:
            pass


# ============================================================
# USER FLOW — STEP 2: GET NAME
# ============================================================

def trial_get_name(message):
    try:
        chat_id = message.chat.id
        cc.drop(message)                     # نامی که کاربر تایپ کرده پاک بشه
        cc.drop_screen(chat_id, "err")        # پیام خطای قبلی (اگه بود) پاک بشه

        raw = (message.text or "").strip()

        if not NAME_PATTERN.match(raw):
            sent = cc.show(
                chat_id,
                "❌ نام نامعتبر است.\n\n"
                "فقط حروف انگلیسی، عدد و آندرلاین مجاز است (بین ۲ تا ۲۰ کاراکتر).\n"
                "دوباره یک نام ارسال کن:",
                key="err"
            )
            bot.register_next_step_handler(sent, trial_get_name)
            return

        name = raw.lower()
        display_username = f"{USERNAME_PREFIX__handlers_trial}.{name}"     # چیزی که به کاربر نشون می‌دیم
        final_username = f"{USERNAME_PREFIX__handlers_trial}_{name}"        # چیزی که واقعاً روی پنل ساخته می‌شود

        if username_taken(final_username):
            sent = cc.show(
                chat_id,
                f"❌ نام <code>{name}</code> قبلاً استفاده شده.\n\n"
                "یک نام دیگر ارسال کن:",
                key="err"
            )
            bot.register_next_step_handler(sent, trial_get_name)
            return

        kb = types.InlineKeyboardMarkup()
        kb.row(
            types.InlineKeyboardButton("✅ تایید و ساخت", callback_data=f"trialgo:{name}"),
            types.InlineKeyboardButton("❌ انصراف", callback_data="trialcancel"),
        )

        # پرامپت مرحله‌ی قبل (و پیام خطای احتمالی) با این صفحه‌ی جدید جایگزین میشه
        cc.show(
            chat_id,
            "🔎 مشخصات سرویس تست:\n\n"
            f"👤 نام کاربری: <code>{display_username}</code>\n\n"
            "تایید می‌کنی؟",
            reply_markup=kb
        )

    except Exception:
        logger__handlers_trial.exception("trial_get_name handler crashed")
        try:
            cc.show(message.chat.id, GENERIC_ERROR_MESSAGE)
        except Exception:
            pass


# ============================================================
# USER FLOW — STEP 3: CONFIRM & CREATE
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "trialcancel")
def trial_cancel(call):
    try:
        safe_answer_callback(call)
        safe_edit_message("❌ لغو شد.", call.message.chat.id, call.message.message_id)
    except Exception:
        logger__handlers_trial.exception("trial_cancel handler crashed")


@bot.callback_query_handler(func=lambda call: call.data.startswith("trialgo:"))
def trial_confirm(call):
    chat_id = call.message.chat.id
    try:
        name = call.data.split(":", 1)[1]
        display_username = f"{USERNAME_PREFIX__handlers_trial}.{name}"
        final_username = f"{USERNAME_PREFIX__handlers_trial}_{name}"

        user = get_user(call.from_user.id)

        if get_setting("trial_enabled", "1") != "1":
            safe_answer_callback(call, "❌ تست رایگان غیرفعال است.", show_alert=True)
            return

        if daily_limit_reached():
            safe_answer_callback(call, "❌ سهمیه‌ی امروز تکمیل شده.", show_alert=True)
            safe_edit_message(DAILY_LIMIT_MESSAGE, chat_id, call.message.message_id, reply_markup=_dead_end_markup())
            return

        limit = int(get_setting("trial_limit", "1"))
        used = count_user_trials(user["id"])

        if used >= limit:
            safe_answer_callback(call, "❌ شما قبلاً از تست رایگان استفاده کرده‌اید.", show_alert=True)
            safe_edit_message(
                "❌ شما قبلاً از تست رایگان استفاده کرده‌اید.",
                chat_id, call.message.message_id, reply_markup=_dead_end_markup()
            )
            return

        if username_taken(final_username):
            safe_answer_callback(call, "❌ این نام همین الان توسط شخص دیگری گرفته شد.", show_alert=True)
            try:
                # صفحه‌ی تاییدِ نام قدیمی پاک میشه، یه پرامپت تازه میاد
                cc.drop_screen(chat_id)
                sent = cc.show(chat_id, "یک نام دیگر ارسال کن:")
                bot.register_next_step_handler(sent, trial_get_name)
            except Exception:
                logger__handlers_trial.exception("re-prompt after username_taken failed")
            return

        try:
            volume = float(get_setting("trial_volume", "5"))
            duration = int(get_setting("trial_duration", "1"))
            devices = int(get_setting("trial_devices", "1"))
        except Exception:
            logger__handlers_trial.exception("reading trial settings failed")
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
            return

        panel = get_trial_panel()

        if not panel:
            safe_answer_callback(call, "❌ در حال حاضر پنل فعالی برای تست وجود ندارد.", show_alert=True)
            return

        safe_answer_callback(call, "⏳ در حال ساخت سرویس...")
        safe_edit_message("⏳ در حال ساخت سرویس تست...", chat_id, call.message.message_id)

        fake_plan = {
            "id": None,
            "name": "Free Trial",
            "price": 0,
            "volume": volume,
            "duration": duration,
            "devices": devices
        }

        try:
            result = pasarguard_create_service(
                panel=panel,
                telegram_user=user,
                plan=fake_plan,
                desired_username=display_username     # pasarguard_api خودش نقطه رو به _ تبدیل می‌کند
            )
        except Exception:
            logger__handlers_trial.exception("pasarguard_create_service crashed")
            try:
                cc.drop_screen(chat_id)  # پیام «⏳ در حال ساخت...» پاک بشه
                cc.show(chat_id, "❌ ساخت تست رایگان انجام نشد (خطای ارتباط با پنل).")
            except Exception:
                pass
            return

        if not result.get("success"):
            try:
                cc.drop_screen(chat_id)
                cc.show(
                    chat_id,
                    f"❌ ساخت تست رایگان انجام نشد.\n\n<code>{result.get('error', 'نامشخص')}</code>",
                    parse_mode="HTML"
                )
            except Exception:
                logger__handlers_trial.exception("sending failure message crashed")
            return

        try:
            service = create_local_service(user=user, plan=fake_plan, panel=panel, result=result)
        except Exception:
            logger__handlers_trial.exception("create_local_service crashed")
            try:
                cc.drop_screen(chat_id)
                cc.show(
                    chat_id,
                    "⚠️ سرویس روی پنل ساخته شد ولی ثبت داخلی آن با خطا مواجه شد. لطفاً به ادمین اطلاع بده."
                )
            except Exception:
                pass
            return

        # ثبت دائمی این‌که کاربر تست رایگان گرفته — حتی اگر بعداً
        # سرویس حذف شود، این رکورد باقی می‌ماند و جلوی تست دوباره را می‌گیرد
        record_trial_usage(user["id"], service.get("id") if isinstance(service, dict) else None)

        # فعال‌سازی رفرال: اگر این کاربر با لینک دعوت اومده باشد، حالا که
        # تست رایگان رو واقعاً گرفته، دعوتش برای دعوت‌کننده شمرده می‌شود
        try:
            pass  # همین فایل
            referral_activate(call.from_user.id, result.get("username", final_username))
        except Exception:
            logger__handlers_trial.exception("referral_activate failed")

        # فقط بعد از موفقیت‌آمیز بودن ساخت سرویس، شمارنده‌ی روزانه افزایش پیدا می‌کند
        increment_today_trial_count()

        volume_display = int(volume) if volume == int(volume) else volume

        try:
            # صفحه‌ی «⏳ در حال ساخت...» پاک میشه؛ پیام موفقیت (با لینک اشتراک)
            # عمداً ردیابی/پاک‌سازی خودکار نمیشه تا کاربر لینکش رو از دست نده.
            cc.drop_screen(chat_id)
            bot.send_message(
                chat_id,
                "🎁 <b>تست رایگان فعال شد!</b>\n\n"
                f"👤 نام کاربری: <code>{result.get('username', final_username)}</code>\n"
                f"📊 حجم: {volume_display} GB\n"
                f"⏳ مدت: {duration} روز\n"
                f"📱 دستگاه: {devices}\n\n"
                f"🔗 لینک اشتراک:\n"
                f"<code>{service['config']}</code>",
                parse_mode="HTML"
            )
        except Exception:
            logger__handlers_trial.exception("sending success message crashed")

    except Exception:
        logger__handlers_trial.exception("trial_confirm handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


# ============================================================
# ADMIN — TRIAL SETTINGS PANEL
# ============================================================

def render_trial_settings(chat_id, message_id=None):
    try:
        enabled = get_setting("trial_enabled", "1") == "1"
        volume = get_setting("trial_volume", "5")
        duration = get_setting("trial_duration", "1")
        devices = get_setting("trial_devices", "1")
        limit = get_setting("trial_limit", "1")
        daily_limit = int(get_setting("trial_daily_limit", "0"))
        daily_used = get_today_trial_count()

        panel_id = get_setting("trial_panel_id", "")
        panel_name = "🔀 خودکار (کمترین فروش)"

        if panel_id:
            try:
                panel = db_execute("SELECT name FROM panels WHERE id=?", (panel_id,), fetchone=True)
                if panel:
                    panel_name = panel["name"]
            except Exception:
                logger__handlers_trial.exception("reading panel name failed")

        daily_limit_display = "بدون محدودیت" if daily_limit <= 0 else f"{daily_used} / {daily_limit}"

        text = (
            "🎁 <b>تنظیمات تست رایگان</b>\n\n"
            f"وضعیت: {'🟢 فعال' if enabled else '🔴 غیرفعال'}\n"
            f"📊 حجم: {volume} GB\n"
            f"⏳ مدت: {duration} روز\n"
            f"📱 دستگاه: {devices}\n"
            f"🔁 سقف استفاده هر کاربر: {limit} بار\n"
            f"📅 سقف روزانه کل ربات: {daily_limit_display}\n"
            f"🖥 پنل تست: {panel_name}\n\n"
            "برای تغییر هرکدام روی دکمه مربوطه بزن:"
        )

        kb = types.InlineKeyboardMarkup()

        kb.add(types.InlineKeyboardButton(
            "🔴 غیرفعال کردن" if enabled else "🟢 فعال کردن",
            callback_data="trialset:toggle"
        ))

        kb.row(
            types.InlineKeyboardButton(f"📊 حجم: {volume}GB", callback_data="trialset:volume"),
            types.InlineKeyboardButton(f"⏳ مدت: {duration}روز", callback_data="trialset:duration"),
        )

        kb.row(
            types.InlineKeyboardButton(f"📱 دستگاه: {devices}", callback_data="trialset:devices"),
            types.InlineKeyboardButton(f"🔁 سقف هرکاربر: {limit}", callback_data="trialset:limit"),
        )

        kb.row(
            types.InlineKeyboardButton(f"📅 سقف روزانه: {daily_limit_display}", callback_data="trialset:daily_limit"),
        )

        kb.add(types.InlineKeyboardButton(f"🖥 پنل تست: {panel_name}", callback_data="trialset:panel"))

        kb.add(types.InlineKeyboardButton("🔙 بازگشت به پنل مدیریت", callback_data="admin_main"))

        if message_id:
            if safe_edit_message(text, chat_id, message_id, reply_markup=kb):
                return
            return

        # ورود اولیه به پنل: صفحه‌ی مدیریت قبلی پاک میشه و این به‌عنوان
        # «صفحه‌ی فعلی ادمین» ردیابی میشه (مثل بقیه‌ی پنل‌های مدیریت)
        sent = cc.show(chat_id, text, key="admin_menu", reply_markup=kb, parse_mode="HTML")
        return sent

    except Exception:
        logger__handlers_trial.exception("render_trial_settings crashed")
        try:
            cc.show(chat_id, GENERIC_ERROR_MESSAGE, key="admin_menu")
        except Exception:
            pass


@bot.message_handler(func=lambda m: m.text == "🎁 مدیریت تست رایگان" and is_admin(m.from_user.id))
def admin_trial_settings(message):
    try:
        bot.clear_step_handler_by_chat_id(message.chat.id)
        cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
        render_trial_settings(message.chat.id)
    except Exception:
        logger__handlers_trial.exception("admin_trial_settings handler crashed")
        try:
            cc.show(message.chat.id, GENERIC_ERROR_MESSAGE, key="admin_menu")
        except Exception:
            pass


# ---------------- TOGGLE ENABLED ----------------

@bot.callback_query_handler(func=lambda call: call.data == "trialset:toggle")
def trial_setting_toggle(call):
    try:
        if not is_admin(call.from_user.id):
            safe_answer_callback(call)
            return

        current = get_setting("trial_enabled", "1")
        set_setting("trial_enabled", "0" if current == "1" else "1")

        safe_answer_callback(call, "✅ تغییر کرد.")
        render_trial_settings(call.message.chat.id, call.message.message_id)

    except Exception:
        logger__handlers_trial.exception("trial_setting_toggle handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


# ---------------- NUMBER SETTINGS (volume / duration / devices / limit / daily_limit) ----------------

NUMBER_SETTINGS = {
    "volume": ("trial_volume", "📊 حجم جدید را به GB ارسال کن (اعشار هم مجاز است، مثال: 0.5):"),
    "duration": ("trial_duration", "⏳ مدت جدید را به روز ارسال کن (فقط عدد):"),
    "devices": ("trial_devices", "📱 تعداد دستگاه جدید را ارسال کن (فقط عدد):"),
    "limit": ("trial_limit", "🔁 سقف استفاده هر کاربر را ارسال کن (فقط عدد):"),
    "daily_limit": (
        "trial_daily_limit",
        "📅 سقف روزانه کل ربات را ارسال کن (فقط عدد).\n"
        "برای غیرفعال کردن محدودیت روزانه، عدد ۰ را ارسال کن:"
    ),
}


def _number_setting_back_markup():
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="trialset:back"))
    return m


@bot.callback_query_handler(func=lambda call: call.data.startswith("trialset:")
                             and call.data.split(":")[1] in NUMBER_SETTINGS)
def trial_setting_number_start(call):
    try:
        if not is_admin(call.from_user.id):
            safe_answer_callback(call)
            return

        key = call.data.split(":")[1]
        _, prompt = NUMBER_SETTINGS[key]
        chat_id = call.message.chat.id

        safe_answer_callback(call)
        # پنل تنظیمات جای همون یه پیام، سوال رو نشون می‌ده (نه یه پیام جدا)
        bot.edit_message_text(
            prompt, chat_id, call.message.message_id,
            reply_markup=_number_setting_back_markup()
        )
        bot.register_next_step_handler_by_chat_id(chat_id, trial_setting_number_save, key)

    except Exception:
        logger__handlers_trial.exception("trial_setting_number_start handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


def trial_setting_number_save(message, key):
    chat_id = message.chat.id
    try:
        cc.drop(message)  # عددی که ادمین تایپ کرده پاک بشه

        # آیدیِ پنلِ تنظیمات که این ورودی برای اونه (اگه به هر دلیلی گم شده
        # بود، یه پیام تازه می‌سازیم که ادامه‌ی کار خراب نشه)
        panel_msg_id = cc.get_screen(chat_id, "admin_menu")

        text = (message.text or "").strip().replace(",", ".")

        def _reask(err_text):
            m = _number_setting_back_markup()
            if panel_msg_id:
                try:
                    bot.edit_message_text(err_text, chat_id, panel_msg_id, reply_markup=m)
                except Exception:
                    cc.show(chat_id, err_text, key="admin_menu", reply_markup=m)
            else:
                cc.show(chat_id, err_text, key="admin_menu", reply_markup=m)
            bot.register_next_step_handler_by_chat_id(chat_id, trial_setting_number_save, key)

        if key == "volume":
            # حجم می‌تواند اعشاری هم باشد (مثلاً 0.5 گیگ)
            try:
                value = float(text)
            except ValueError:
                value = -1

            if value <= 0:
                _reask("❌ لطفاً یک عدد بزرگ‌تر از صفر ارسال کن (اعشار هم مجاز است، مثال: 0.5):")
                return

            # اگر عدد صحیح بود بدون اعشار ذخیره شود (5 نه 5.0)
            text = str(int(value)) if value == int(value) else str(value)

        elif key == "daily_limit":
            # سقف روزانه: عدد ۰ یعنی «بدون محدودیت» و مجاز است
            if not text.isdigit():
                _reask("❌ لطفاً فقط یک عدد صحیح (۰ یا بیشتر) ارسال کن:")
                return

        else:
            if not text.isdigit() or int(text) <= 0:
                _reask("❌ لطفاً فقط یک عدد بزرگ‌تر از صفر ارسال کن:")
                return

        setting_key, _ = NUMBER_SETTINGS[key]
        set_setting(setting_key, text)

        # برمی‌گردیم به همون پیامِ پنل و صفحه‌ی تنظیمات رو رفرش می‌کنیم
        render_trial_settings(chat_id, panel_msg_id)

    except Exception:
        logger__handlers_trial.exception("trial_setting_number_save handler crashed")
        try:
            cc.show(chat_id, GENERIC_ERROR_MESSAGE, key="admin_menu")
        except Exception:
            pass


# ---------------- PANEL SELECTION ----------------

@bot.callback_query_handler(func=lambda call: call.data == "trialset:panel")
def trial_setting_panel_list(call):
    try:
        if not is_admin(call.from_user.id):
            safe_answer_callback(call)
            return

        panels = db_execute("""
        SELECT * FROM panels
        WHERE active=1
        ORDER BY name
        """, fetchall=True)

        kb = types.InlineKeyboardMarkup()

        kb.add(types.InlineKeyboardButton(
            "🔀 خودکار (کمترین فروش)",
            callback_data="trialpanelset:auto"
        ))

        for panel in panels or []:
            kb.add(types.InlineKeyboardButton(
                panel["name"],
                callback_data=f"trialpanelset:{panel['id']}"
            ))

        kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data="trialset:back"))

        safe_answer_callback(call)
        safe_edit_message(
            "🖥 کدام پنل برای صدور تست رایگان استفاده شود؟",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=kb
        )

    except Exception:
        logger__handlers_trial.exception("trial_setting_panel_list handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("trialpanelset:"))
def trial_setting_panel_save(call):
    try:
        if not is_admin(call.from_user.id):
            safe_answer_callback(call)
            return

        value = call.data.split(":", 1)[1]
        set_setting("trial_panel_id", "" if value == "auto" else value)

        safe_answer_callback(call, "✅ ذخیره شد.")
        render_trial_settings(call.message.chat.id, call.message.message_id)

    except Exception:
        logger__handlers_trial.exception("trial_setting_panel_save handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


@bot.callback_query_handler(func=lambda call: call.data == "trialset:back")
def trial_setting_back(call):
    try:
        if not is_admin(call.from_user.id):
            safe_answer_callback(call)
            return

        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        safe_answer_callback(call)
        render_trial_settings(call.message.chat.id, call.message.message_id)

    except Exception:
        logger__handlers_trial.exception("trial_setting_back handler crashed")
        try:
            safe_answer_callback(call, GENERIC_ERROR_MESSAGE, show_alert=True)
        except Exception:
            pass


# ==================== handlers_referral ====================
# ============================================================
# handlers_referral.py
# چالش دعوت دوستان: دعوت ۷ نفر => ۱۰ گیگ (بعد از ۲ روز بررسی)
#
# ضد سوءاستفاده:
#  - هر آیدی تلگرام فقط یک بار برای همیشه در جدول referrals ثبت می‌شود
#    (PRIMARY KEY)، پس خروج و ورود دوباره‌ی همان افراد شمرده نمی‌شود
#  - فقط کاربر کاملاً جدید (که قبلاً در جدول users نبوده) معتبر است
#  - رفرال فقط بعد از «گرفتن واقعی تست رایگان» فعال می‌شود
#  - بعد از ۴۸ ساعت دوباره همه‌ی ۷ نفر بررسی می‌شوند (عضویت/بلاک)
#  - هر کاربر فقط یک بار در عمرش جایزه می‌گیرد
#  - خودرفرالی ممنوع، و تأیید دستی ادمین (قابل خاموش شدن)
# ============================================================

import time
import logging
import threading
import secrets

from telebot import types
from telebot.apihelper import ApiTelegramException

from config import bot
from core import db_execute, get_setting, set_setting
from core import get_user, is_admin
from core import pasarguard_create_service
from core import create_local_service
pass  # همین فایل

logger__handlers_referral = logging.getLogger(__name__)

# ------------------------- تنظیمات ثابت (اینجا ویرایش کن) -------------------------
CHECK_SERVICE_EXISTS = False         # اگر True باشد سرویس تست دعوت‌شده باید هنوز در services باشد
WORKER_INTERVAL = 600                # هر چند ثانیه جایزه‌های رسیده بررسی شوند
WORKER_FIRST_DELAY = 60              # تأخیر اولین اجرا (تا init_db فرصت اجرا داشته باشد)
# ------------------------------------------------------------------------------------

_pay_lock = threading.Lock()
_bot_username_cache = {"v": None}


# ============================================================
# DB
# ============================================================

def init_referral_tables():
    db_execute("""
    CREATE TABLE IF NOT EXISTS referrals (
        invited_id INTEGER PRIMARY KEY,
        inviter_id INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        service_username TEXT,
        created_at INTEGER NOT NULL,
        activated_at INTEGER
    )
    """)
    db_execute("CREATE INDEX IF NOT EXISTS idx_ref_inviter ON referrals(inviter_id, status)")
    db_execute("""
    CREATE TABLE IF NOT EXISTS referral_rewards (
        inviter_id INTEGER PRIMARY KEY,
        status TEXT NOT NULL,
        reached_at INTEGER,
        eligible_at INTEGER,
        paid_at INTEGER,
        service_username TEXT
    )
    """)


try:
    init_referral_tables()
except Exception:
    logger__handlers_referral.exception("init_referral_tables failed")


# ============================================================
# HELPERS
# ============================================================

def _cfg_int(key, default):
    try:
        return int(float(get_setting(key, str(default))))
    except Exception:
        return default


def _target():
    return max(1, _cfg_int("ref_target", 7))


def _safe_send(chat_id, text, **kw):
    try:
        return bot.send_message(chat_id, text, parse_mode="HTML", **kw)
    except Exception:
        logger__handlers_referral.exception("send_message failed for %s", chat_id)
        return None


def _bot_username():
    if not _bot_username_cache["v"]:
        _bot_username_cache["v"] = bot.get_me().username
    return _bot_username_cache["v"]


def _user_exists(tg_id):
    """اگر خطا بدهد True برمی‌گرداند (محتاطانه: رفرال ثبت نشود)."""
    try:
        return get_user(tg_id) is not None
    except Exception:
        logger__handlers_referral.exception("_user_exists failed")
        return True


def _referral_row(invited_id):
    return db_execute("SELECT * FROM referrals WHERE invited_id=?", (invited_id,), fetchone=True)


def _count(inviter_id, status):
    row = db_execute(
        "SELECT COUNT(*) c FROM referrals WHERE inviter_id=? AND status=?",
        (inviter_id, status), fetchone=True
    )
    return row["c"] if row else 0


def _get_reward(inviter_id):
    return db_execute("SELECT * FROM referral_rewards WHERE inviter_id=?", (inviter_id,), fetchone=True)


# ============================================================
# STEP 1: ثبت دعوت (در هندلر /start صدا زده شود، قبل از ساخت کاربر)
# ============================================================

def capture_referral(message):
    try:
        if get_setting("ref_enabled", "1") != "1":
            return False

        parts = (message.text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].startswith("ref_"):
            return False

        inviter = parts[1][4:]
        if not inviter.isdigit():
            return False

        inviter = int(inviter)
        invited = message.from_user.id

        if message.from_user.is_bot or inviter == invited:
            return False
        if _referral_row(invited):
            return False                  # قبلاً ثبت شده؛ دعوت‌کننده هرگز عوض نمی‌شود
        if _user_exists(invited):
            return False                  # کاربر قدیمی است
        if not _user_exists(inviter):
            return False                  # دعوت‌کننده‌ی نامعتبر

        db_execute("""
        INSERT OR IGNORE INTO referrals (invited_id, inviter_id, status, created_at)
        VALUES (?, ?, 'pending', ?)
        """, (invited, inviter, int(time.time())))
        return True

    except Exception:
        logger__handlers_referral.exception("capture_referral failed")
        return False


# ============================================================
# STEP 2: فعال‌شدن رفرال بعد از گرفتن تست رایگان
# ============================================================

def referral_activate(invited_tg_id, service_username=None):
    try:
        row = _referral_row(invited_tg_id)
        if not row or row["status"] != "pending":
            return

        db_execute("""
        UPDATE referrals SET status='active', activated_at=?, service_username=?
        WHERE invited_id=? AND status='pending'
        """, (int(time.time()), service_username, invited_tg_id))

        inviter = row["inviter_id"]
        count = _count(inviter, "active")
        target = _target()

        if count >= target and not _get_reward(inviter):
            now_ts = int(time.time())
            wait_h = _cfg_int("ref_wait_hours", 48)
            db_execute("""
            INSERT OR IGNORE INTO referral_rewards (inviter_id, status, reached_at, eligible_at)
            VALUES (?, 'waiting', ?, ?)
            """, (inviter, now_ts, now_ts + wait_h * 3600))
            _safe_send(
                inviter,
                f"🎉 <b>{target} نفر از دعوت‌هات ثبت شد!</b>\n\n"
                f"بعد از {wait_h} ساعت وضعیت دعوت‌شده‌ها بررسی می‌شه و جایزه‌ات فعال می‌شه.\n"
                "⚠️ تا اون موقع دعوت‌شده‌ها نباید ربات رو ترک کنن."
            )
        elif not _get_reward(inviter):
            _safe_send(inviter, f"✅ یک نفر جدید با دعوت تو ثبت شد!\nپیشرفت: <b>{count} از {target}</b>")

    except Exception:
        logger__handlers_referral.exception("referral_activate failed")


# ============================================================
# STEP 3: بررسی نهایی بعد از ۴۸ ساعت
# ============================================================

def _is_still_valid(ref):
    invited = ref["invited_id"]

    # ۱) بلاک نکردن ربات
    try:
        bot.send_chat_action(invited, "typing")
    except ApiTelegramException as e:
        if getattr(e, "error_code", None) == 403:
            return False
    except Exception:
        logger__handlers_referral.exception("chat_action check failed")

    # ۲) عضویت در کانال (اختیاری)
    if get_setting("force_join_enabled", "0") == "1":
        channel = get_setting("force_join_channel", "").strip()
        if channel:
            try:
                st = bot.get_chat_member(channel, invited).status
                if st in ("left", "kicked"):
                    return False
            except Exception:
                logger__handlers_referral.exception("get_chat_member failed")

    # ۳) وجود سرویس تست (اختیاری)
    if CHECK_SERVICE_EXISTS and ref["service_username"]:
        try:
            row = db_execute("SELECT id FROM services WHERE username=? LIMIT 1",
                             (ref["service_username"],), fetchone=True)
            if not row:
                return False
        except Exception:
            logger__handlers_referral.exception("service exists check failed")

    return True


def _notify_admins(text, kb=None):
    try:
        rows = db_execute(
            "SELECT telegram_id FROM admins WHERE is_active=1", fetchall=True
        ) or []
    except Exception:
        logger__handlers_referral.exception("reading admins failed")
        rows = []
    for r in rows:
        _safe_send(r["telegram_id"], text, reply_markup=kb)


def _review_markup(inviter):
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ تأیید و ارسال", callback_data=f"refok:{inviter}"),
        types.InlineKeyboardButton("❌ رد", callback_data=f"refno:{inviter}"),
    )
    return kb


def _process_one(reward):
    inviter = reward["inviter_id"]
    refs = db_execute("""
    SELECT * FROM referrals WHERE inviter_id=? AND status='active'
    ORDER BY activated_at
    """, (inviter,), fetchall=True) or []

    valid = 0
    for ref in refs:
        if _is_still_valid(ref):
            valid += 1
        else:
            db_execute("UPDATE referrals SET status='left' WHERE invited_id=?", (ref["invited_id"],))

    target = _target()

    if valid < target:
        db_execute("DELETE FROM referral_rewards WHERE inviter_id=? AND status='waiting'", (inviter,))
        _safe_send(
            inviter,
            f"⚠️ تعدادی از دعوت‌شده‌هات ربات رو ترک کردن و حذف شدن.\n"
            f"پیشرفت فعلی: <b>{valid} از {target}</b>\n"
            "با دعوت افراد جدید دوباره می‌تونی به هدف برسی."
        )
        return

    if get_setting("ref_manual_approve", "1") == "1":
        db_execute("UPDATE referral_rewards SET status='review' WHERE inviter_id=? AND status='waiting'", (inviter,))
        _safe_send(inviter, "✅ بررسی انجام شد و همه‌ی دعوت‌ها معتبر بود. جایزه‌ات به‌زودی ارسال می‌شه.")
        _notify_admins(
            f"🎁 درخواست جایزه‌ی رفرال\nکاربر: <code>{inviter}</code>\nهمه‌ی {target} دعوت معتبر است.",
            _review_markup(inviter)
        )
    else:
        _pay(inviter)


def process_due_rewards():
    rows = db_execute("""
    SELECT * FROM referral_rewards WHERE status='waiting' AND eligible_at<=?
    """, (int(time.time()),), fetchall=True) or []
    for r in rows:
        try:
            _process_one(r)
        except Exception:
            logger__handlers_referral.exception("process reward failed for %s", r["inviter_id"])


_worker_started = {"v": False}


def _worker_loop():
    time.sleep(WORKER_FIRST_DELAY)
    while True:
        try:
            process_due_rewards()
        except Exception:
            logger__handlers_referral.exception("referral worker loop failed")
        time.sleep(WORKER_INTERVAL)


def start_referral_worker():
    if _worker_started["v"]:
        return
    _worker_started["v"] = True
    t = threading.Thread(target=_worker_loop, daemon=True, name="referral-worker")
    t.start()


# ============================================================
# پرداخت جایزه (ساخت سرویس جدید روی پنل)
# ============================================================

def _free_username(inviter):
    final = f"{USERNAME_PREFIX__handlers_trial}_ref{inviter}"
    display = f"{USERNAME_PREFIX__handlers_trial}.ref{inviter}"
    for _ in range(5):
        if not username_taken(final):
            return display
        suffix = secrets.token_hex(2)
        final = f"{USERNAME_PREFIX__handlers_trial}_ref{inviter}{suffix}"
        display = f"{USERNAME_PREFIX__handlers_trial}.ref{inviter}{suffix}"
    return display


def _pay(inviter):
    """برمی‌گرداند (موفق؟، پیام)."""
    with _pay_lock:
        reward = _get_reward(inviter)
        if not reward or reward["status"] not in ("waiting", "review"):
            return False, "قبلاً پردازش شده"

        prev_status = reward["status"]
        db_execute("UPDATE referral_rewards SET status='paying' WHERE inviter_id=?", (inviter,))

        try:
            user = get_user(inviter)
            panel = get_trial_panel()
            if not panel:
                raise RuntimeError("پنل فعالی وجود ندارد")

            gb = float(get_setting("ref_reward_gb", "10"))
            days = _cfg_int("ref_reward_days", 30)
            devices = _cfg_int("trial_devices", 1)

            plan = {"id": None, "name": "Referral Reward", "price": 0,
                    "volume": gb, "duration": days, "devices": devices}

            result = pasarguard_create_service(
                panel=panel, telegram_user=user, plan=plan,
                desired_username=_free_username(inviter)
            )
            if not result.get("success"):
                raise RuntimeError(result.get("error", "نامشخص"))

            service = create_local_service(user=user, plan=plan, panel=panel, result=result)

            db_execute("""
            UPDATE referral_rewards SET status='paid', paid_at=?, service_username=?
            WHERE inviter_id=?
            """, (int(time.time()), result.get("username"), inviter))

            gb_show = int(gb) if gb == int(gb) else gb
            _safe_send(
                inviter,
                "🎁 <b>جایزه‌ی دعوت دوستان فعال شد!</b>\n\n"
                f"📊 حجم: {gb_show} GB\n⏳ مدت: {days} روز\n\n"
                f"🔗 لینک اشتراک:\n<code>{service['config']}</code>"
            )
            return True, "ارسال شد"

        except Exception as e:
            logger__handlers_referral.exception("reward payment failed")
            db_execute("UPDATE referral_rewards SET status=? WHERE inviter_id=?", (prev_status, inviter))
            return False, str(e)


# ============================================================
# ادمین: تأیید / رد
# ============================================================

@bot.callback_query_handler(func=lambda c: c.data.startswith("refok:") or c.data.startswith("refno:"))
def referral_admin_decision(call):
    try:
        if not is_admin(call.from_user.id):
            bot.answer_callback_query(call.id)
            return

        action, inviter = call.data.split(":", 1)
        inviter = int(inviter)

        if action == "refok":
            ok, msg = _pay(inviter)
            bot.answer_callback_query(call.id, ("✅ " if ok else "❌ ") + msg, show_alert=not ok)
            if ok:
                bot.edit_message_text(f"✅ جایزه برای <code>{inviter}</code> ارسال شد.",
                                      call.message.chat.id, call.message.message_id, parse_mode="HTML")
        else:
            db_execute("""
            UPDATE referral_rewards SET status='rejected'
            WHERE inviter_id=? AND status IN ('waiting','review')
            """, (inviter,))
            bot.answer_callback_query(call.id, "رد شد.")
            bot.edit_message_text(f"❌ جایزه‌ی <code>{inviter}</code> رد شد.",
                                  call.message.chat.id, call.message.message_id, parse_mode="HTML")
            _safe_send(inviter, "❌ متأسفانه درخواست جایزه‌ی دعوت دوستان تأیید نشد.")

    except Exception:
        logger__handlers_referral.exception("referral_admin_decision crashed")


@bot.message_handler(commands=["refpending"], func=lambda m: is_admin(m.from_user.id))
def referral_pending(message):
    try:
        rows = db_execute("SELECT * FROM referral_rewards WHERE status='review'", fetchall=True) or []
        if not rows:
            _safe_send(message.chat.id, "موردی در انتظار تأیید نیست.")
            return
        for r in rows:
            _safe_send(message.chat.id, f"🎁 کاربر <code>{r['inviter_id']}</code>",
                       reply_markup=_review_markup(r["inviter_id"]))
    except Exception:
        logger__handlers_referral.exception("referral_pending crashed")


REF_SETTINGS = {
    "enabled": "ref_enabled",        # 1 / 0
    "target": "ref_target",          # تعداد دعوت لازم
    "gb": "ref_reward_gb",           # حجم جایزه
    "days": "ref_reward_days",       # اعتبار جایزه
    "wait": "ref_wait_hours",        # ساعت انتظار قبل از بررسی
    "manual": "ref_manual_approve",  # 1 = تأیید دستی ادمین
}


@bot.message_handler(commands=["refset"], func=lambda m: is_admin(m.from_user.id))
def referral_set(message):
    try:
        parts = (message.text or "").split()
        if len(parts) == 3 and parts[1] in REF_SETTINGS:
            try:
                float(parts[2])
            except ValueError:
                _safe_send(message.chat.id, "❌ مقدار باید عدد باشد.")
                return
            set_setting(REF_SETTINGS[parts[1]], parts[2])
            _safe_send(message.chat.id, f"✅ <code>{parts[1]}</code> = <code>{parts[2]}</code>")
            return

        cur = "\n".join(f"{k} = <code>{get_setting(v, '-')}</code>" for k, v in REF_SETTINGS.items())
        _safe_send(message.chat.id, "استفاده: <code>/refset target 7</code>\n\n" + cur)
    except Exception:
        logger__handlers_referral.exception("referral_set crashed")


@bot.message_handler(commands=["refstats"], func=lambda m: is_admin(m.from_user.id))
def referral_stats(message):
    try:
        def cnt(table, status=None):
            if status:
                r = db_execute(f"SELECT COUNT(*) c FROM {table} WHERE status=?", (status,), fetchone=True)
            else:
                r = db_execute(f"SELECT COUNT(*) c FROM {table}", fetchone=True)
            return r["c"] if r else 0

        _safe_send(
            message.chat.id,
            "📊 <b>آمار رفرال</b>\n\n"
            f"دعوت‌های ثبت‌شده: {cnt('referrals')}\n"
            f"فعال: {cnt('referrals', 'active')}\n"
            f"خارج‌شده: {cnt('referrals', 'left')}\n"
            f"در انتظار بررسی: {cnt('referral_rewards', 'waiting')}\n"
            f"در انتظار تأیید ادمین: {cnt('referral_rewards', 'review')}\n"
            f"جایزه‌های پرداخت‌شده: {cnt('referral_rewards', 'paid')}"
        )
    except Exception:
        logger__handlers_referral.exception("referral_stats crashed")


# ============================================================
# کاربر: /myref
# ============================================================

@bot.message_handler(commands=["myref"])
@bot.message_handler(func=lambda m: m.text == "🎉 دعوت دوستان")
def my_referral(message):
    try:
        if get_setting("ref_enabled", "1") != "1":
            _safe_send(message.chat.id, "❌ چالش دعوت دوستان فعلاً غیرفعال است.")
            return

        uid = message.from_user.id
        target = _target()
        gb = get_setting("ref_reward_gb", "10")
        wait_h = _cfg_int("ref_wait_hours", 48)
        active = _count(uid, "active")
        pending = _count(uid, "pending")
        reward = _get_reward(uid)

        link = f"https://t.me/{_bot_username()}?start=ref_{uid}"

        if reward and reward["status"] == "paid":
            status = "🎁 جایزه‌ات قبلاً دریافت شده."
        elif reward and reward["status"] in ("waiting", "review", "paying"):
            status = f"⏳ هدف کامل شد؛ جایزه بعد از بررسی ({wait_h} ساعت) فعال می‌شه."
        elif reward and reward["status"] == "rejected":
            status = "❌ درخواست جایزه‌ات تأیید نشد."
        else:
            status = f"📈 پیشرفت: <b>{min(active, target)} از {target}</b>"

        text = (
            "🤝 <b>چالش دعوت دوستان</b>\n\n"
            f"{target} نفر رو دعوت کن، {gb} گیگ هدیه بگیر!\n\n"
            "شرایط:\n"
            "• فقط کاربر جدید حساب می‌شه\n"
            "• دعوت‌شده باید تست رایگان رو بگیره\n"
            f"• {wait_h} ساعت بعد از تکمیل هدف، همه بررسی می‌شن؛ اگه کسی ربات رو ترک کرده باشه حساب نمی‌شه\n"
            "• هر نفر فقط یک بار جایزه می‌گیره\n\n"
            f"{status}\n"
            f"👥 منتظر گرفتن تست: {pending} نفر\n\n"
            f"🔗 لینک اختصاصی تو:\n<code>{link}</code>"
        )
        _safe_send(message.chat.id, text)

    except Exception:
        logger__handlers_referral.exception("my_referral crashed")


# job بررسی جایزه‌ها خودکار با ایمپورت این فایل شروع می‌شود
start_referral_worker()


# ==================== handlers_shop ====================
# ============================================================
# handlers_shop.py  [نسخه‌ی اصلاح‌شده]
# نمایش پنل‌ها، پلن‌های هر پنل، جزئیات پلن و سرویس‌های کاربر
#
# تغییرات این نسخه:
#   - کل مسیر «پنل → پلن → نام → روش پرداخت» روی یک پیام ادیت
#     میشه (دیگه پیام حذف/ارسال دوباره نداریم، صفحه نمی‌پره)
#   - پیام خطای نام هم روی همون صفحه نشون داده میشه
#   - کیبورد منوی کاربر دست‌نخورده می‌مونه (مخفی نمیشه)
#   - [فیکس 409] چک وجود نام روی پنل «fail-closed» شد: اگه پنل جواب
#     نداد/خطا داد، کاربر به مرحله‌ی پرداخت نمیره و ازش خواسته میشه
#     چند لحظه بعد دوباره تلاش کنه (قبلاً بی‌صدا رد میشد و بعد از
#     پرداخت خطای 409 می‌گرفتیم)
#   - [ظاهر جدید] دکمه‌ی هر پلن با قالب یکسان:
#     💎 60 گیگ ┃ 360,000 تومان ┃ 60 روز
#   - [ظاهر جدید] دکمه‌ی پنل‌ها فقط اسم پنل
#   - [سرویس‌های من] سرویس‌های مشتری‌های نماینده (reseller_id) نمایش
#     داده نمیشن؛ فقط خریدهای خود ربات و تست رایگان
#   - [سرویس‌های من] به‌جای حجم/مدت، اسمی که کاربر انتخاب کرده نمایش
#     داده میشه (در لیست و عنوان جزئیات)
#   - [حذف تمیز] اگه سرویس روی پنل وجود نداشت (مثلاً ادمین از پنل
#     پاکش کرده)، کاربر همیشه می‌تونه از ربات حذفش کنه
# ============================================================
import re
from datetime import datetime

from telebot import types
from config import bot
from core import db_execute, get_setting
from core import internal_user_id, get_user, is_superadmin
pass  # همین فایل
from core import force_join_markup, user_keyboard
from core import (
    pasarguard_get_user_usage,
    pasarguard_delete_service,
    pasarguard_username_exists,
)
import core as cc

USERNAME_PREFIX__handlers_shop = "virangarvpn."

# chat_id -> message_id صفحه‌ی خرید (برای ادیت روی همون پیام)
_buy_screen = {}


# ============================================================
# HELPERS
# ============================================================

def _screen(chat_id, text, kb, message_id=None):
    """
    اگه message_id داشته باشیم همون پیام رو ادیت می‌کنه، وگرنه پیام جدید.
    شناسه‌ی پیام نهایی رو برمی‌گردونه.
    """
    if message_id:
        try:
            bot.edit_message_text(
                text, chat_id, message_id,
                reply_markup=kb, parse_mode="HTML"
            )
            return message_id
        except Exception as e:
            if "message is not modified" in str(e):
                return message_id
    sent = cc.show(chat_id, text, reply_markup=kb, parse_mode="HTML")
    return sent.message_id if sent else None


_menu_ready = set()  # چت‌هایی که پیام حامل کیبورد منو براشون ساخته شده


def _ensure_menu_keyboard(chat_id, telegram_id):
    """
    مطمئن میشه پیام حامل کیبورد منو (با کلید جدا، user_menu) تو چت هست.
    تلگرام کیبورد پایین رو به همین پیام وصل می‌کنه؛ چون با کلید جدا ثبت
    میشه، صفحه‌های بعدی (خرید، سرویس‌های من و...) پاکش نمی‌کنن.
    فقط یک بار برای هر چت (تا ریستارت بعدی بات) ساخته میشه.
    """
    if chat_id in _menu_ready:
        return
    try:
        cc.show(
            chat_id,
            "🏠 منوی اصلی",
            key="user_menu",
            reply_markup=user_keyboard(is_super_admin=is_superadmin(telegram_id))
        )
        _menu_ready.add(chat_id)
    except Exception:
        pass


def _is_not_found(result):
    """True اگه خطای پنل یعنی این کاربر روی پنل وجود نداره."""
    err = str((result or {}).get("error", "")).lower()
    return any(k in err for k in ("404", "not found", "not exist", "یافت نشد", "پیدا نشد"))


# ============================================================
# STYLE HELPERS — قالب دکمه‌ی پلن‌ها
# ============================================================

RLM = "\u200f"
RLI = "\u2067"   # شروع جزیره‌ی راست‌چین
PDI = "\u2069"   # پایان جزیره


def _seg(text):
    """هر تیکه جدا چیده میشه تا عدد و واحد از هم جدا نشن."""
    return f"{RLI}{text}{PDI}"


def _duration_label(days):
    return f"{int(days)} روز"


# ============================================================
# STEP 1: PANEL LIST — تنها جایی که دکمه «منوی اصلی» دارد
# ============================================================

def active_panels_with_plans():
    return db_execute("""
    SELECT DISTINCT panels.*
    FROM panels
    JOIN plans ON plans.panel_id = panels.id
    WHERE panels.active=1 AND plans.active=1
    ORDER BY panels.id
    """, fetchall=True)


def panels_keyboard():
    panels = active_panels_with_plans()
    kb = types.InlineKeyboardMarkup()
    for panel in panels:
        kb.add(
            types.InlineKeyboardButton(
                f"{RLM}{panel['name']}",
                callback_data=f"buypanel:{panel['id']}"
            )
        )
    kb.add(
        types.InlineKeyboardButton("🏠 بازگشت به منوی اصلی", callback_data="go_home")
    )
    return kb, panels


@bot.message_handler(func=lambda m: m.text == "🛒 خرید VPN")
def buy_vpn(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    if not force_join_ok(message.from_user.id):
        cc.show(
            message.chat.id,
            "🔒 ابتدا عضو کانال شوید.",
            reply_markup=force_join_markup()
        )
        return
    _ensure_menu_keyboard(message.chat.id, message.from_user.id)
    show_panels(message.chat.id)


def show_panels(chat_id, message_id=None):
    kb, panels = panels_keyboard()
    if not panels:
        _screen(chat_id, "❌ در حال حاضر هیچ پنل فعالی با پلن موجود نیست.",
                _no_panel_markup(), message_id)
        return
    new_id = _screen(
        chat_id,
        "🖥 <b>انتخاب سرویس</b>\n"
        "━━━━━━━━━━━━━━\n"
        "💎 یکی از سرویس‌ها رو انتخاب کن 👇",
        kb,
        message_id
    )
    if new_id:
        _buy_screen[chat_id] = new_id


def _no_panel_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


@bot.callback_query_handler(func=lambda call: call.data == "buy_back_home")
def buy_back_home(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    # همون پیام به لیست پنل‌ها تبدیل میشه (حذف و ارسال دوباره نداریم)
    show_panels(call.message.chat.id, call.message.message_id)


# ============================================================
# STEP 2: PLAN LIST (per panel) — فقط «بازگشت» دارد، بدون منوی اصلی
# ============================================================

def plans_keyboard(panel_id):
    plans = db_execute("""
    SELECT * FROM plans
    WHERE active=1 AND panel_id=?
    ORDER BY sort_order, id
    """, (panel_id,), fetchall=True)
    kb = types.InlineKeyboardMarkup()
    for plan in plans:
        text = (
            f"{RLM}💎 "
            f"{_seg(str(plan['volume']) + ' گیگ')} ┃ "
            f"{_seg(format(plan['price'], ',') + ' تومان')} ┃ "
            f"{_seg(_duration_label(plan['duration']))}"
        )
        kb.add(
            types.InlineKeyboardButton(
                text,
                callback_data=f"buyplan:{plan['id']}"
            )
        )
    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="buy_back_home")
    )
    return kb, plans


@bot.callback_query_handler(func=lambda call: call.data.startswith("buypanel:"))
def select_panel(call):
    # اگه از مرحله‌ی «گرفتن نام» برگشته، دیگه منتظر متن نمی‌مونیم
    bot.clear_step_handler_by_chat_id(call.message.chat.id)

    panel_id = int(call.data.split(":")[1])
    panel = db_execute(
        "SELECT * FROM panels WHERE id=? AND active=1",
        (panel_id,),
        fetchone=True
    )
    if not panel:
        bot.answer_callback_query(call.id, "این پنل دیگر فعال نیست.", show_alert=True)
        return

    kb, plans = plans_keyboard(panel_id)
    bot.answer_callback_query(call.id)

    if not plans:
        new_id = _screen(
            call.message.chat.id,
            f"<b>{panel['name']}</b>\n\n"
            "❌ برای این پنل هنوز پلنی تعریف نشده.",
            kb,
            call.message.message_id
        )
    else:
        new_id = _screen(
            call.message.chat.id,
            f"پنل: <b>{panel['name']}</b>\n\n"
            "💎 یکی از پلن‌های زیر را انتخاب کنید:",
            kb,
            call.message.message_id
        )
    if new_id:
        _buy_screen[call.message.chat.id] = new_id


# ============================================================
# STEP 3: PLAN DETAILS -> ASK CUSTOM NAME — فقط «بازگشت»
# ============================================================

def _plan_prompt_text(plan, error=None):
    text = (
        "💎 <b>جزئیات پلن</b>\n\n"
        f"📦 نام: {plan['name']}\n"
        f"📊 حجم: {plan['volume']} GB\n"
        f"⏳ مدت: {plan['duration']} روز\n"
        f"📱 دستگاه: {plan['devices']}\n"
        f"💰 قیمت: {plan['price']:,} تومان\n\n"
    )
    if error:
        text += f"{error}\n\n"
    text += (
        "🏷 یک نام دلخواه (فقط حروف انگلیسی کوچک و عدد) برای سرویس خود ارسال کنید:\n\n"
        f"نام نهایی به‌صورت <code>{USERNAME_PREFIX__handlers_shop}nameshoma</code> ساخته می‌شود.\n"
        "مثال: <code>ali</code>"
    )
    return text


def _plan_prompt_markup(panel_id):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"buypanel:{panel_id}"))
    return kb


@bot.callback_query_handler(func=lambda call: call.data.startswith("buyplan:"))
def select_plan(call):
    plan_id = int(call.data.split(":")[1])
    plan = db_execute(
        "SELECT * FROM plans WHERE id=? AND active=1",
        (plan_id,),
        fetchone=True
    )
    if not plan:
        bot.answer_callback_query(call.id, "پلن پیدا نشد", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id

    # همون پیامِ لیست پلن‌ها به صفحه‌ی جزئیات تبدیل میشه
    new_id = _screen(
        chat_id,
        _plan_prompt_text(plan),
        _plan_prompt_markup(plan["panel_id"]),
        call.message.message_id
    )
    if new_id:
        _buy_screen[chat_id] = new_id

    bot.register_next_step_handler_by_chat_id(chat_id, receive_username, plan_id)


def receive_username(message, plan_id):
    chat_id = message.chat.id
    cc.drop(message)  # نامی که کاربر تایپ کرده پاک بشه
    screen_id = _buy_screen.get(chat_id)

    plan = db_execute(
        "SELECT * FROM plans WHERE id=? AND active=1",
        (plan_id,),
        fetchone=True
    )
    if not plan:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="buy_back_home"))
        _screen(chat_id, "❌ این پلن دیگر موجود نیست.", kb, screen_id)
        return

    kb = _plan_prompt_markup(plan["panel_id"])

    def _ask_again(error):
        """همون صفحه رو با پیام خطا نشون میده و منتظر نام جدید می‌مونه."""
        new_id = _screen(chat_id, _plan_prompt_text(plan, error=error), kb, screen_id)
        if new_id:
            _buy_screen[chat_id] = new_id
        bot.register_next_step_handler_by_chat_id(chat_id, receive_username, plan_id)

    raw = (message.text or "").strip().lower()

    if not re.fullmatch(r"[a-z0-9_]{2,20}", raw):
        _ask_again(
            "❌ <b>نام نامعتبر است.</b> فقط حروف انگلیسی کوچک، عدد و _ "
            "(۲ تا ۲۰ کاراکتر). دوباره ارسال کنید:"
        )
        return

    username = f"{USERNAME_PREFIX__handlers_shop}{raw}"

    # نکته‌ی مهم: pasarguard_api موقع ساخت کاربر هر کاراکتر غیر از
    # حروف/عدد/_ (مثل نقطه) رو به _ تبدیل می‌کنه. یعنی نامِ واقعی روی پنل
    # «virangarvpn_ali» می‌شه، نه «virangarvpn.ali». برای همین همه‌ی چک‌ها
    # باید روی نامِ تبدیل‌شده هم انجام بشن، وگرنه نام تکراری پیدا نمی‌شه.
    panel_username = re.sub(r"[^a-zA-Z0-9_]", "_", username).strip("_")

    existing_service = db_execute(
        "SELECT id FROM services WHERE username IN (?, ?)",
        (username, panel_username),
        fetchone=True
    )
    existing_pending_payment = db_execute(
        "SELECT id FROM payments WHERE custom_username IN (?, ?) AND status='pending'",
        (username, panel_username),
        fetchone=True
    )

    if existing_service or existing_pending_payment:
        _ask_again(
            "❌ <b>این نام قبلاً استفاده شده</b> یا در انتظار تأیید یک "
            "پرداخت دیگر است. یک نام دیگر انتخاب کنید:"
        )
        return

    # ---- چک وجود نام روی خود پنل (جلوگیری از خطای 409) ----
    # fail-closed: اگه نتونستیم مطمئن بشیم، جلو نمی‌ریم.
    panel = db_execute(
        "SELECT * FROM panels WHERE id=? AND active=1",
        (plan["panel_id"],),
        fetchone=True
    )
    if not panel:
        _ask_again("❌ این پنل فعلاً در دسترس نیست. کمی بعد دوباره تلاش کنید.")
        return

    # چک اول: تابع مخصوص وجود نام
    try:
        check = pasarguard_username_exists(panel, panel_username)
    except Exception:
        check = {}
    exists_on_panel = bool(check.get("success") and check.get("exists"))

    # چک دوم (مستقل از تابع بالا): اگه دریافت مصرف کاربر از پنل موفق باشه
    # یعنی این کاربر روی پنل هست. همین تابع تو «سرویس‌های من» کار می‌کنه.
    if not exists_on_panel:
        try:
            usage = pasarguard_get_user_usage(panel, panel_username)
            if usage.get("success"):
                exists_on_panel = True
        except Exception:
            pass

    print("USERNAME_CHECK:", username, check, "exists:", exists_on_panel, flush=True)

    if exists_on_panel:
        _ask_again(
            "❌ <b>این نام کاربری قبلاً ثبت شده است.</b> "
            "یک نام دیگر انتخاب کنید:"
        )
        return
    # ---------------------------------------------------------------

    show_payment_methods(chat_id, message.from_user.id, plan, username, screen_id)


# ============================================================
# STEP 4: PAYMENT METHOD SELECTION — فقط «بازگشت»
# ============================================================

def show_payment_methods(chat_id, telegram_id, plan, username, message_id=None):
    user = get_user(telegram_id)
    balance = user["balance"] if user else 0

    text = (
        "✅ <b>تأیید سفارش</b>\n\n"
        f"💎 پلن: {plan['name']}\n"
        f"💰 قیمت: {plan['price']:,} تومان\n"
        f"🏷 نام سرویس: <code>{username}</code>\n\n"
        f"💰 موجودی کیف پول شما: {balance:,} تومان\n\n"
        "روش پرداخت را انتخاب کنید:"
    )
    kb = types.InlineKeyboardMarkup()
    if get_setting("manual_payment_enabled", "1") == "1":
        kb.add(
            types.InlineKeyboardButton(
                "💳 کارت به کارت",
                callback_data=f"manual:{plan['id']}:{username}"
            )
        )
    kb.add(
        types.InlineKeyboardButton(
            "💰 پرداخت از کیف پول",
            callback_data=f"walletpay:{plan['id']}:{username}"
        )
    )
    if get_setting("online_payment_enabled", "0") == "1":
        kb.add(
            types.InlineKeyboardButton(
                "🌐 پرداخت آنلاین",
                callback_data=f"online:{plan['id']}"
            )
        )
    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data=f"buypanel:{plan['panel_id']}"
        )
    )
    new_id = _screen(chat_id, text, kb, message_id or _buy_screen.get(chat_id))
    if new_id:
        _buy_screen[chat_id] = new_id


# ============================================================
# MY SERVICES — HELPERS
# ============================================================

def progress_bar(used, total, length=10):
    if not total or total <= 0:
        pct = 0
    else:
        pct = min(1, used / total)
    filled = int(pct * length)
    return "🟩" * filled + "⬜️" * (length - filled) + f"  {int(pct * 100)}٪"


def days_left(expires_at):
    if not expires_at:
        return None
    try:
        expire_dt = datetime.strptime(expires_at, "%Y-%m-%d %H:%M:%S")
        delta = (expire_dt - datetime.utcnow()).days
        return delta
    except Exception:
        return None


def _safe_get__handlers_shop(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return value if value is not None else default


def service_label(service):
    if not service["plan_id"]:
        return "🎁 سرویس تست"

    volume = service["volume"]
    total_duration = _safe_get__handlers_shop(service, "total_duration_days")

    if total_duration is None:
        total_duration = _safe_get__handlers_shop(service, "plan_duration", 0)

    return f"{volume}GB {total_duration}روزه"


def _short_name(service):
    """نامی که کاربر خودش انتخاب کرده، بدون پیشوند virangarvpn."""
    username = service["username"] or ""
    for prefix in (USERNAME_PREFIX__handlers_shop, USERNAME_PREFIX__handlers_shop.replace(".", "_")):
        if username.startswith(prefix):
            return username[len(prefix):] or username
    return username or service_label(service)


def _services_list_keyboard(services):
    kb = types.InlineKeyboardMarkup()
    for service in services:
        status_icon = "🟢" if service["status"] == "active" else "🔴"
        remaining_days = days_left(service["expires_at"])
        days_str = (
            f" ┃ {remaining_days} روز"
            if remaining_days is not None and remaining_days >= 0
            else ""
        )

        kb.add(
            types.InlineKeyboardButton(
                f"{status_icon} {_short_name(service)}{days_str}",
                callback_data=f"service:{service['id']}"
            )
        )
    kb.add(
        types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home")
    )
    return kb


def _get_user_services(telegram_id):
    """فقط سرویس‌های خرید از خود ربات و تست رایگان؛ مشتری‌های نماینده نه."""
    user_id = internal_user_id(telegram_id)
    return db_execute("""
    SELECT services.*, plans.name AS plan_name, plans.duration AS plan_duration
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.user_id=?
      AND (services.reseller_id IS NULL OR services.reseller_id=0)
    ORDER BY services.id DESC
    """, (user_id,), fetchall=True)


def _get_panel_for_service(service):
    try:
        panel_id = service["panel_id"]
    except (KeyError, IndexError):
        return None

    if not panel_id:
        return None

    return db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)


# ============================================================
# MY SERVICES — LIST
# ============================================================

def _no_service_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🛒 خرید سرویس", callback_data="buy_back_home"))
    if "🎁 تست رایگان" in MENU_SHORTCUTS:
        idx = MENU_SHORTCUTS.index("🎁 تست رایگان")
        kb.add(types.InlineKeyboardButton("🎁 دریافت تست رایگان", callback_data=f"go_menu:{idx}"))
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


@bot.message_handler(func=lambda m: m.text == "🔐 سرویس‌های من")
def my_services(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    _ensure_menu_keyboard(message.chat.id, message.from_user.id)
    services = _get_user_services(message.from_user.id)

    if not services:
        cc.show(
            message.chat.id,
            "📭 شما هنوز سرویسی ندارید.\n\n"
            "می‌تونی از دکمه‌های زیر یه سرویس بخری یا اول یه تست رایگان بگیری:",
            reply_markup=_no_service_markup()
        )
        return

    kb = _services_list_keyboard(services)

    cc.show(
        message.chat.id,
        "🔐 <b>سرویس‌های من</b>\n\n"
        "یکی از سرویس‌های زیر را انتخاب کن:",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "services_back")
def services_back(call):
    bot.answer_callback_query(call.id)

    services = _get_user_services(call.from_user.id)

    if not services:
        bot.edit_message_text(
            "📭 شما هنوز سرویسی ندارید.",
            call.message.chat.id,
            call.message.message_id
        )
        return

    kb = _services_list_keyboard(services)

    bot.edit_message_text(
        "🔐 <b>سرویس‌های من</b>\n\n"
        "یکی از سرویس‌های زیر را انتخاب کن:",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# بازگشت یکسان به منوی اصلی — همه‌جای ربات همین را صدا می‌زنند
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "go_home")
def go_home(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _buy_screen.pop(call.message.chat.id, None)

    # اگه این پیام یه «صفحه‌ی منو/مرحله» بود، همینجا پاک میشه.
    # اگه پیام دیگه‌ای بود (مثلاً کانفیگ یا رسید)، پاک نمیشه و فقط دکمه‌هاش برداشته میشه.
    if cc.is_screen(call.message.chat.id, call.message.message_id):
        cc.drop_screen(call.message.chat.id)
        cc.safe_delete(call.message.chat.id, call.message.message_id)
    else:
        try:
            bot.edit_message_reply_markup(
                call.message.chat.id,
                call.message.message_id,
                reply_markup=None
            )
        except Exception:
            pass

    # پیامِ حامل کیبورد منو با کلید جدا (user_menu) ثبت میشه تا صفحه‌های
    # بعدی (لیست سرویس‌ها، خرید و...) پاکش نکنن؛ تلگرام کیبورد پایین رو به
    # همین پیام وصل می‌کنه و اگه پاک بشه، کیبورد هم ناپدید میشه.
    cc.show(
        call.message.chat.id,
        "🏠 بازگشت به منوی اصلی",
        key="user_menu",
        reply_markup=user_keyboard(
            is_super_admin=is_superadmin(call.from_user.id)
        )
    )
    _menu_ready.add(call.message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data == "services_home_back")
def services_home_back(call):
    go_home(call)


# ============================================================
# MY SERVICES — DETAILS (+ مصرف زنده از پنل + دکمه بروزرسانی)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("service:"))
def service_details(call):
    service_id = int(call.data.split(":")[1])
    user_id = internal_user_id(call.from_user.id)

    # panel_id: اول از خود سرویس (برای تست رایگان هم کار کنه)، بعد از پلن
    service = db_execute("""
    SELECT services.*, plans.name AS plan_name,
           COALESCE(services.panel_id, plans.panel_id) AS panel_id
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.id=? AND services.user_id=?
    """, (
        service_id,
        user_id
    ), fetchone=True)

    if not service:
        bot.answer_callback_query(
            call.id,
            "سرویس پیدا نشد.",
            show_alert=True
        )
        return

    used_volume = service["used_volume"]
    total_volume = service["volume"]
    live_note = ""
    panel = _get_panel_for_service(service)

    if panel and service["username"]:
        try:
            usage = pasarguard_get_user_usage(panel, service["username"])
        except Exception as e:
            usage = {"success": False, "error": str(e)}

        if usage.get("success"):
            used_volume = round(usage["used_gb"], 2)
            if usage.get("data_limit_gb"):
                total_volume = round(usage["data_limit_gb"], 2)
            db_execute(
                "UPDATE services SET used_volume=?, volume=? WHERE id=?",
                (used_volume, total_volume, service_id)
            )
        elif _is_not_found(usage):
            live_note = (
                "\n⚠️ این سرویس روی سرور وجود ندارد (احتمالاً حذف شده). "
                "می‌تونی با دکمه‌ی «حذف سرویس» از لیستت پاکش کنی."
            )
        else:
            live_note = "\n⚠️ دریافت مصرف زنده از پنل ناموفق بود؛ آخرین مقدار ذخیره‌شده نمایش داده می‌شود."

    remaining_volume = max(0, total_volume - used_volume)
    remaining_days = days_left(service["expires_at"])

    status_map = {
        "active": "🟢 فعال",
        "expired": "🔴 منقضی شده",
        "disabled": "⚫️ غیرفعال",
    }
    status_text = status_map.get(service["status"], service["status"])

    if remaining_days is None:
        days_text = "نامشخص"
    elif remaining_days < 0:
        days_text = "منقضی شده ❗️"
    else:
        days_text = f"{remaining_days} روز"

    text = (
        f"🔐 <b>{_short_name(service)}</b>\n\n"
        f"👤 نام کاربری: <code>{service['username'] or '---'}</code>\n"
        f"📌 وضعیت: {status_text}\n"
        f"⏳ زمان باقی‌مانده: {days_text}\n\n"
        f"📊 <b>حجم مصرفی</b>\n"
        f"{progress_bar(used_volume, total_volume)}\n"
        f"مصرف‌شده: {used_volume} GB از {total_volume} GB\n"
        f"باقی‌مانده: {remaining_volume} GB\n\n"
        f"📱 تعداد دستگاه مجاز: {service['devices']}"
        f"{live_note}"
    )

    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("🔐 دریافت کانفیگ", callback_data=f"config:{service_id}")
    )
    kb.add(
        types.InlineKeyboardButton("🔄 تمدید سرویس", callback_data=f"renew:{service_id}"),
        types.InlineKeyboardButton("📈 افزایش حجم", callback_data=f"increase:{service_id}")
    )
    kb.add(
        types.InlineKeyboardButton("🗑 حذف سرویس", callback_data=f"delsvc_ask:{service_id}")
    )
    kb.add(
        types.InlineKeyboardButton("🔄 بروزرسانی", callback_data=f"service:{service_id}")
    )
    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت به لیست سرویس‌ها", callback_data="services_back")
    )

    bot.answer_callback_query(call.id)
    try:
        bot.edit_message_text(
            text,
            call.message.chat.id,
            call.message.message_id,
            reply_markup=kb,
            parse_mode="HTML"
        )
    except Exception as e:
        if "message is not modified" not in str(e):
            raise


@bot.callback_query_handler(func=lambda call: call.data.startswith("config:"))
def service_config(call):
    service_id = int(call.data.split(":")[1])
    user_id = internal_user_id(call.from_user.id)
    service = db_execute("""
    SELECT * FROM services
    WHERE id=? AND user_id=?
    """, (service_id, user_id), fetchone=True)

    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    config = service["config"] or "لینک اشتراک هنوز موجود نیست."

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"service:{service_id}"))

    bot.answer_callback_query(call.id)
    # به‌جای ارسال پیام جدید، همون پیام جزئیات به صفحه‌ی کانفیگ تبدیل میشه
    # (با «بازگشت» دوباره به جزئیات برمی‌گرده) تا پیام تکراری نمونه.
    bot.edit_message_text(
        f"🔗 <b>لینک اشتراک سرویس</b>\n\n"
        f"<code>{config}</code>",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# حذف سرویس — با تأییدیه
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("delsvc_ask:"))
def delete_service_ask(call):
    service_id = int(call.data.split(":")[1])
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("✅ بله، حذف کن", callback_data=f"delsvc_confirm:{service_id}"),
        types.InlineKeyboardButton("❌ انصراف", callback_data=f"service:{service_id}")
    )

    bot.answer_callback_query(call.id)
    bot.edit_message_text(
        "⚠️ <b>حذف سرویس</b>\n\n"
        "با تأیید، این سرویس از لیست سرویس‌های شما حذف می‌شود "
        "(اگر روی پنل هم هنوز فعال باشد، از آنجا نیز حذف می‌شود).\n"
        "این عمل قابل بازگشت نیست. آیا مطمئنید؟",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("delsvc_confirm:"))
def delete_service_confirm(call):
    service_id = int(call.data.split(":")[1])
    user_id = internal_user_id(call.from_user.id)

    service = db_execute("""
    SELECT services.*,
           COALESCE(services.panel_id, plans.panel_id) AS panel_id
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.id=? AND services.user_id=?
    """, (service_id, user_id), fetchone=True)

    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    panel_warning = ""
    panel = _get_panel_for_service(service)
    if panel and service["username"]:
        try:
            result = pasarguard_delete_service(panel, service["username"])
        except Exception as e:
            result = {"success": False, "error": str(e)}

        # اگه روی پنل نبود یعنی از قبل حذف شده؛ هشدار لازم نیست
        if not result.get("success") and not _is_not_found(result):
            panel_warning = (
                "\n\n⚠️ سرویس از ربات حذف شد، ولی حذف از پنل انجام نشد. "
                "اگه مشکل داشتی به پشتیبانی بگو."
            )

    db_execute("DELETE FROM services WHERE id=?", (service_id,))

    bot.answer_callback_query(call.id, "✅ سرویس حذف شد.")

    services = _get_user_services(call.from_user.id)
    if not services:
        bot.edit_message_text(
            f"📭 شما هیچ سرویسی ندارید.{panel_warning}",
            call.message.chat.id,
            call.message.message_id
        )
        return

    kb = _services_list_keyboard(services)
    bot.edit_message_text(
        f"🔐 <b>سرویس‌های من</b>\n\n"
        f"یکی از سرویس‌های زیر را انتخاب کن:{panel_warning}",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ==================== handlers_renewal ====================
# ============================================================
# handlers_renewal.py  [نسخه‌ی کامل با فاکتور ریالی + تایید خودکار]
# تمدید سرویس و افزایش حجم — همیشه اول روی پنل PasarGuard اعمال
# می‌شود و فقط در صورت موفقیت پنل، دیتابیس داخلی آپدیت می‌شود.
# افزایش حجم دقیقاً مثل تمدید عمل می‌کند (هم حجم هم زمان اضافه
# می‌شود) و از روی جدول renewal_plans خوانده می‌شود.
# بعد از هر تمدید/افزایش موفق، total_duration_days نیز جمع می‌شود
# تا برچسب سرویس (مثل «20GB 60روزه») همیشه واقعی و به‌روز بماند.
#
# کارت‌به‌کارت: فاکتور ریالی (مبلغ یکتا + تایید خودکار با پیامک بانک)؛
# اگه گوشی آفلاین یا تایید خودکار خاموش باشه، حالت دستی
# (عکس رسید + تایید ادمین).
# ============================================================
from datetime import datetime, timedelta

from telebot import types
from config import bot
from core import db_execute, get_setting, now
from core import internal_user_id, get_user
from core import pasarguard_apply_renewal
from payment import prepare_card_payment, invoice_text, invoice_kb
import core as cc


# ============================================================
# HELPERS
# ============================================================

def _get_owned_service(service_id, telegram_id):
    user_id = internal_user_id(telegram_id)
    return db_execute("""
    SELECT services.*, plans.name AS plan_name, plans.price AS plan_price,
           plans.duration AS plan_duration, plans.volume AS plan_volume,
           plans.panel_id AS panel_id
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.id=? AND services.user_id=?
    """, (service_id, user_id), fetchone=True)


def _get_panel(panel_id):
    if not panel_id:
        return None
    return db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)


def _extend_expiry(current_expiry, days):
    base = datetime.utcnow()
    if current_expiry:
        try:
            current_dt = datetime.strptime(current_expiry, "%Y-%m-%d %H:%M:%S")
            if current_dt > base:
                base = current_dt
        except Exception:
            pass
    return (base + timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")


def _safe_get__handlers_renewal(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return value if value is not None else default


def _unique_of(payment):
    """مبلغ یکتای پرداخت (اگه ستونش هست و مقدار داره)، وگرنه None."""
    try:
        if "unique_amount" in payment.keys():
            return payment["unique_amount"]
    except Exception:
        pass
    return None


def _next_total_duration(service, added_days):
    """
    مجموع روزهای خریداری‌شده تا الان + روزهای این تمدید/افزایش.
    اگر تا حالا هیچ تمدیدی انجام نشده (ستون خالی است)، از مدت
    پلن اصلی خرید به‌عنوان مقدار پایه استفاده می‌شود.
    """
    current_total = _safe_get__handlers_renewal(service, "total_duration_days")
    if current_total is None:
        current_total = _safe_get__handlers_renewal(service, "plan_duration", 0)
    return current_total + int(added_days)


# ============================================================
# کارت‌به‌کارت مشترک (تمدید + افزایش حجم)
# ============================================================

def _create_card_payment(telegram_id, service_id, plan_id, ptype, price, days, volume):
    """
    یک پرداخت در انتظار (awaiting) می‌سازه و اگه تایید خودکار فعاله مبلغ یکتا می‌گیره.
    خروجی: (payment_id, مبلغی که باید نشون داده بشه, auto یا نه)
    """
    user_id = internal_user_id(telegram_id)

    # درخواست‌های در انتظارِ قبلیِ تمدید/افزایش همین کاربر منقضی بشن (مبلغ یکتاشون آزاد میشه)
    db_execute(
        "UPDATE payments SET status='expired', updated_at=? "
        "WHERE user_id=? AND status='awaiting' AND type IN ('renew','increase')",
        (now(), user_id)
    )
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method, type, target_service_id,
     extra_days, extra_volume, status, created_at, updated_at)
    VALUES (?, ?, ?, 'manual', ?, ?, ?, ?, 'awaiting', ?, ?)
    """, (user_id, plan_id, price, ptype, service_id, days, volume, now(), now()))
    payment_id = db_execute(
        "SELECT id FROM payments WHERE user_id=? AND status='awaiting' "
        "AND type=? AND target_service_id=? ORDER BY id DESC LIMIT 1",
        (user_id, ptype, service_id), fetchone=True
    )["id"]

    # None => گوشی آفلاین / تایید خودکار خاموش / مبلغ آزاد نمونده => حالت دستی
    pay_amount = prepare_card_payment(payment_id, price)
    auto = pay_amount is not None
    return payment_id, (pay_amount if auto else price), auto


def _card_text(title, detail_lines, price, pay_amount, auto, card, holder, payment_id):
    """فاکتور ریالی مشترک (همون ظاهر خرید پلن)."""
    return invoice_text(
        payment_id, title, price, pay_amount, card, holder, auto, detail_lines
    )


def _store_receipt(message, payment_id):
    """
    رسید رو روی payment ثبت می‌کنه و وضعیت رو برمی‌گردونه:
    ("pending", auto) | ("approved", False) | ("invalid", False)
    """
    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment or payment["user_id"] != internal_user_id(message.from_user.id):
        return "invalid", False
    if payment["status"] == "approved":
        return "approved", False

    db_execute(
        "UPDATE payments SET receipt_file_id=?, receipt_type='photo', "
        "status='pending', updated_at=? WHERE id=? AND status='awaiting'",
        (message.photo[-1].file_id, now(), payment_id)
    )

    # اگه همین لحظه خودکار تأیید شد یا درخواست منقضی/لغو شده بود
    fresh = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not fresh or fresh["status"] != "pending":
        if fresh and fresh["status"] == "approved":
            return "approved", False
        return "invalid", False
    return "pending", bool(_unique_of(fresh))


def _receipt_reply(chat_id, state, auto, what):
    if state == "approved":
        cc.show(chat_id, "✅ پرداخت شما قبلاً تأیید شده.")
    elif state == "invalid":
        cc.show(chat_id, "❌ این فاکتور دیگر معتبر نیست (لغو یا منقضی شده). دوباره از اول شروع کن.")
    elif auto:
        cc.show(
            chat_id,
            "✅ رسید شما ثبت شد.\n\n"
            "⏳ اگه واریز با مبلغ دقیق انجام شده باشه خودکار تأیید میشه، "
            "وگرنه منتظر بررسی مدیریت باشید."
        )
    else:
        cc.show(
            chat_id,
            "✅ رسید شما ثبت شد.\n\n"
            f"⏳ درخواست {what} در انتظار بررسی مدیریت است."
        )


# ============================================================
# RENEW — STEP 1: نمایش جزئیات و انتخاب روش پرداخت
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renew:") and call.data.count(":") == 1)
def renew_service(call):
    service_id = int(call.data.split(":")[1])
    service = _get_owned_service(service_id, call.from_user.id)

    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    if not service["plan_id"]:
        bot.answer_callback_query(
            call.id,
            "این یک سرویس تست است و از این طریق قابل تمدید نیست. با پشتیبانی تماس بگیرید.",
            show_alert=True
        )
        return

    current_remaining = max(0, service["volume"] - service["used_volume"])
    new_remaining_estimate = current_remaining + service["plan_volume"]

    text = (
        "🔄 <b>تمدید سرویس</b>\n\n"
        f"📦 پلن: {service['plan_name']}\n"
        f"➕ حجم اضافه‌شونده: {service['plan_volume']} GB\n"
        f"📊 باقیمانده فعلی: {current_remaining} GB\n"
        f"📊 باقیمانده بعد از تمدید: تقریباً {new_remaining_estimate} GB\n"
        f"⏳ مدت اضافه‌شونده: {service['plan_duration']} روز\n"
        f"💰 هزینه: {service['plan_price']:,} تومان\n\n"
        "با تمدید، این مقدار حجم و زمان به سرویس فعلی اضافه می‌شود.\n"
        "مصرف قبلی شما صفر نمی‌شود؛ فقط سقف حجم بالا می‌رود.\n\n"
        "روش پرداخت را انتخاب کنید:"
    )
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💰 پرداخت از کیف پول", callback_data=f"renewwallet:{service_id}"))
    if get_setting("manual_payment_enabled", "1") == "1":
        kb.add(types.InlineKeyboardButton("💳 کارت به کارت", callback_data=f"renewcard:{service_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"service:{service_id}"))

    bot.answer_callback_query(call.id)
    bot.edit_message_text(
        text,
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# RENEW — پرداخت از کیف پول (فوری)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewwallet:"))
@with_discount
def renew_wallet(call):
    service_id = int(call.data.split(":")[1])
    service = _get_owned_service(service_id, call.from_user.id)

    if not service or not service["plan_id"]:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    user = get_user(call.from_user.id)
    price = dc_price(call, service["plan_price"])

    if user["balance"] < price:
        bot.answer_callback_query(
            call.id,
            f"❌ موجودی کافی نیست.\nموجودی: {user['balance']:,} | هزینه: {price:,}",
            show_alert=True
        )
        return

    panel = _get_panel(service["panel_id"])
    if not panel or not service["username"]:
        bot.answer_callback_query(
            call.id,
            "❌ اطلاعات پنل این سرویس ناقص است. به پشتیبانی اطلاع دهید.",
            show_alert=True
        )
        return

    panel_result = pasarguard_apply_renewal(
        panel, service["username"], service["plan_volume"], service["plan_duration"]
    )
    if not panel_result.get("success"):
        bot.answer_callback_query(
            call.id,
            f"❌ تمدید روی پنل ناموفق بود: {panel_result.get('error', 'خطای نامشخص')}",
            show_alert=True
        )
        return

    new_total_volume = round(panel_result["data_limit_gb"], 2)
    new_expiry = datetime.utcfromtimestamp(panel_result["expire"]).strftime("%Y-%m-%d %H:%M:%S")
    new_total_duration = _next_total_duration(service, service["plan_duration"])

    db_execute("UPDATE users SET balance=balance-? WHERE id=?", (price, user["id"]))
    db_execute("""
    UPDATE services
    SET volume=?, expires_at=?, status='active', updated_at=?, total_duration_days=?
    WHERE id=?
    """, (new_total_volume, new_expiry, now(), new_total_duration, service_id))
    db_execute("""
    INSERT INTO transactions
    (user_id, amount, type, description, reference, created_at)
    VALUES (?, ?, 'debit', ?, ?, ?)
    """, (user["id"], -price, f"تمدید سرویس {service['plan_name']}", f"renew:{service_id}", now()))
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method, type, target_service_id,
     extra_days, extra_volume, status, created_at, updated_at)
    VALUES (?, ?, ?, 'wallet_renew', 'renew', ?, ?, ?, 'approved', ?, ?)
    """, (
        user["id"], service["plan_id"], price, service_id,
        service["plan_duration"], service["plan_volume"], now(), now()
    ))
    dc_link(call)

    remaining_after = round(max(0, new_total_volume - service["used_volume"]), 2)

    bot.answer_callback_query(call.id, "✅ سرویس با موفقیت تمدید شد.")
    cc.safe_delete(call.message.chat.id, call.message.message_id)  # صفحه‌ی تمدید پاک بشه
    cc.show(
        call.message.chat.id,
        f"🎉 <b>تمدید موفق</b>\n\n"
        f"📦 برچسب جدید سرویس: <code>{new_total_volume}GB {new_total_duration}روزه</code>\n"
        f"📊 باقیمانده فعلی: <code>{remaining_after} GB</code>\n"
        f"📅 تاریخ انقضای جدید: <code>{new_expiry}</code>",
        parse_mode="HTML"
    )


# ============================================================
# RENEW — کارت به کارت (فاکتور ریالی؛ خودکار با پیامک، یا دستی با تأیید ادمین)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewcard:"))
@with_discount
def renew_card(call):
    service_id = int(call.data.split(":")[1])
    service = _get_owned_service(service_id, call.from_user.id)

    if not service or not service["plan_id"]:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")
    if not card:
        bot.answer_callback_query(call.id, "پرداخت کارت به کارت فعلاً تنظیم نشده.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)

    price = dc_price(call, service["plan_price"])
    payment_id, pay_amount, auto = _create_card_payment(
        call.from_user.id, service_id, service["plan_id"], "renew",
        price, service["plan_duration"], service["plan_volume"]
    )
    dc_link(call, payment_id)

    text = _card_text("تمدید سرویس", [], price, pay_amount, auto, card, holder, payment_id)
    cc.safe_delete(chat_id, call.message.message_id)  # صفحه‌ی روش پرداخت پاک بشه
    cc.show(chat_id, text, parse_mode="HTML", reply_markup=invoice_kb(payment_id, auto))
    bot.register_next_step_handler_by_chat_id(
        chat_id, receive_renew_receipt, service_id, payment_id
    )


def receive_renew_receipt(message, service_id, payment_id):
    cc.drop(message)                       # عکس/پیام کاربر از چت پاک بشه (file_id معتبر می‌مونه)
    cc.drop_screen(message.chat.id, "err")  # پیام خطای قبلی (اگه بود) پاک بشه

    if not message.photo:
        cc.show(message.chat.id, "❌ لطفاً تصویر رسید را ارسال کن.", key="err")
        bot.register_next_step_handler_by_chat_id(
            message.chat.id, receive_renew_receipt, service_id, payment_id
        )
        return

    state, auto = _store_receipt(message, payment_id)
    _receipt_reply(message.chat.id, state, auto, "تمدید")


# ============================================================
# INCREASE VOLUME — STEP 1: نمایش پلن‌های افزایش حجم (از renewal_plans)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("increase:") and call.data.count(":") == 1)
def increase_service(call):
    service_id = int(call.data.split(":")[1])
    service = _get_owned_service(service_id, call.from_user.id)

    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    packages = db_execute(
        "SELECT * FROM renewal_plans WHERE active=1 AND panel_id=? ORDER BY sort_order ASC, id ASC",
        (service["panel_id"],),
        fetchall=True
    )

    if not packages:
        bot.answer_callback_query(
            call.id,
            "فعلاً هیچ پلن افزایش حجمی برای پنل این سرویس تعریف نشده. با پشتیبانی تماس بگیرید.",
            show_alert=True
        )
        return

    kb = types.InlineKeyboardMarkup()
    for pkg in packages:
        kb.add(
            types.InlineKeyboardButton(
                f"📈 {pkg['name']} — {pkg['volume']}GB / {pkg['duration']}روز — {pkg['price']:,} تومان",
                callback_data=f"incpkg:{service_id}:{pkg['id']}"
            )
        )
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"service:{service_id}"))

    bot.answer_callback_query(call.id)
    bot.edit_message_text(
        "📈 <b>افزایش حجم سرویس</b>\n\n"
        "با انتخاب هرکدام از پلن‌های زیر، هم حجم و هم زمان سرویس شما اضافه می‌شود:",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# INCREASE VOLUME — STEP 2: انتخاب روش پرداخت
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("incpkg:"))
def increase_package_selected(call):
    _, service_id, pkg_id = call.data.split(":")
    service_id = int(service_id)
    pkg_id = int(pkg_id)

    service = _get_owned_service(service_id, call.from_user.id)
    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    pkg = db_execute(
        "SELECT * FROM renewal_plans WHERE id=? AND active=1",
        (pkg_id,),
        fetchone=True
    )
    if not pkg:
        bot.answer_callback_query(call.id, "این پلن دیگر فعال نیست.", show_alert=True)
        return

    text = (
        "📈 <b>تأیید افزایش حجم</b>\n\n"
        f"🏷 پلن: {pkg['name']}\n"
        f"➕ حجم: {pkg['volume']} GB\n"
        f"⏳ مدت: {pkg['duration']} روز\n"
        f"💰 قیمت: {pkg['price']:,} تومان\n\n"
        "با تأیید، این حجم و زمان به سرویس فعلی شما اضافه می‌شود.\n\n"
        "روش پرداخت را انتخاب کنید:"
    )
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💰 پرداخت از کیف پول", callback_data=f"incwallet:{service_id}:{pkg_id}"))
    if get_setting("manual_payment_enabled", "1") == "1":
        kb.add(types.InlineKeyboardButton("💳 کارت به کارت", callback_data=f"inccard:{service_id}:{pkg_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"increase:{service_id}"))

    bot.answer_callback_query(call.id)
    bot.edit_message_text(
        text,
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# INCREASE VOLUME — پرداخت از کیف پول (فوری)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("incwallet:"))
def increase_wallet(call):
    _, service_id, pkg_id = call.data.split(":")
    service_id = int(service_id)
    pkg_id = int(pkg_id)

    service = _get_owned_service(service_id, call.from_user.id)
    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    pkg = db_execute(
        "SELECT * FROM renewal_plans WHERE id=? AND active=1",
        (pkg_id,),
        fetchone=True
    )
    if not pkg:
        bot.answer_callback_query(call.id, "این پلن دیگر فعال نیست.", show_alert=True)
        return

    user = get_user(call.from_user.id)
    if user["balance"] < pkg["price"]:
        bot.answer_callback_query(
            call.id,
            f"❌ موجودی کافی نیست.\nموجودی: {user['balance']:,} | هزینه: {pkg['price']:,}",
            show_alert=True
        )
        return

    panel = _get_panel(service["panel_id"])
    if not panel or not service["username"]:
        bot.answer_callback_query(
            call.id,
            "❌ اطلاعات پنل این سرویس ناقص است.",
            show_alert=True
        )
        return

    result = pasarguard_apply_renewal(panel, service["username"], pkg["volume"], pkg["duration"])
    if not result.get("success"):
        bot.answer_callback_query(
            call.id,
            f"❌ افزایش حجم روی پنل ناموفق بود: {result.get('error')}",
            show_alert=True
        )
        return

    new_total_volume = round(result["data_limit_gb"], 2)
    new_expiry = datetime.utcfromtimestamp(result["expire"]).strftime("%Y-%m-%d %H:%M:%S")
    new_total_duration = _next_total_duration(service, pkg["duration"])

    db_execute("UPDATE users SET balance=balance-? WHERE id=?", (pkg["price"], user["id"]))
    db_execute("""
    UPDATE services
    SET volume=?, expires_at=?, status='active', updated_at=?, total_duration_days=?
    WHERE id=?
    """, (new_total_volume, new_expiry, now(), new_total_duration, service_id))
    db_execute("""
    INSERT INTO transactions
    (user_id, amount, type, description, reference, created_at)
    VALUES (?, ?, 'debit', ?, ?, ?)
    """, (user["id"], -pkg["price"], f"افزایش حجم ({pkg['name']})", f"increase:{service_id}", now()))
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method, type, target_service_id,
     extra_days, extra_volume, status, created_at, updated_at)
    VALUES (?, ?, ?, 'wallet_increase', 'increase', ?, ?, ?, 'approved', ?, ?)
    """, (
        user["id"], service["plan_id"], pkg["price"], service_id,
        pkg["duration"], pkg["volume"], now(), now()
    ))

    remaining_after = round(max(0, new_total_volume - service["used_volume"]), 2)

    bot.answer_callback_query(call.id, "✅ حجم و زمان با موفقیت اضافه شد.")
    cc.safe_delete(call.message.chat.id, call.message.message_id)  # صفحه‌ی افزایش حجم پاک بشه
    cc.show(
        call.message.chat.id,
        f"🎉 <b>افزایش حجم موفق</b>\n\n"
        f"📦 برچسب جدید سرویس: <code>{new_total_volume}GB {new_total_duration}روزه</code>\n"
        f"📊 باقیمانده فعلی: <code>{remaining_after} GB</code>\n"
        f"📅 تاریخ انقضای جدید: <code>{new_expiry}</code>",
        parse_mode="HTML"
    )


# ============================================================
# INCREASE VOLUME — کارت به کارت (فاکتور ریالی؛ خودکار با پیامک، یا دستی با تأیید ادمین)
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("inccard:"))
def increase_card(call):
    _, service_id, pkg_id = call.data.split(":")
    service_id = int(service_id)
    pkg_id = int(pkg_id)

    service = _get_owned_service(service_id, call.from_user.id)
    if not service:
        bot.answer_callback_query(call.id, "سرویس پیدا نشد.", show_alert=True)
        return

    pkg = db_execute(
        "SELECT * FROM renewal_plans WHERE id=? AND active=1",
        (pkg_id,),
        fetchone=True
    )
    if not pkg:
        bot.answer_callback_query(call.id, "این پلن دیگر فعال نیست.", show_alert=True)
        return

    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")
    if not card:
        bot.answer_callback_query(call.id, "پرداخت کارت به کارت فعلاً تنظیم نشده.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)

    uid = call.from_user.id

    def invoice(off, code, screen_id):
        payment_id, pay_amount, auto = _create_card_payment(
            uid, service_id, service["plan_id"], "increase",
            pkg["price"] - off, pkg["duration"], pkg["volume"]
        )

        dc_record(payment_id, code, uid, off)

        details = [
            f"🏷 پلن: {pkg['name']}",
            f"➕ حجم: {pkg['volume']} GB",
            f"⏳ مدت: {pkg['duration']} روز",
        ]
        text = _card_text("افزایش حجم", details, pkg["price"] - off, pay_amount, auto, card, holder, payment_id)
        cc.safe_delete(chat_id, screen_id)  # صفحه‌ی روش پرداخت پاک بشه
        cc.show(chat_id, text, parse_mode="HTML", reply_markup=invoice_kb(payment_id, auto))
        bot.register_next_step_handler_by_chat_id(
            chat_id, receive_increase_receipt, service_id, pkg_id, payment_id
        )

    dc_ask_then(chat_id, uid, call.message.message_id, pkg["price"],
                f"increase:{service_id}", invoice)


def receive_increase_receipt(message, service_id, pkg_id, payment_id):
    cc.drop(message)                       # عکس/پیام کاربر از چت پاک بشه (file_id معتبر می‌مونه)
    cc.drop_screen(message.chat.id, "err")  # پیام خطای قبلی (اگه بود) پاک بشه

    if not message.photo:
        cc.show(message.chat.id, "❌ لطفاً تصویر رسید را ارسال کن.", key="err")
        bot.register_next_step_handler_by_chat_id(
            message.chat.id, receive_increase_receipt, service_id, pkg_id, payment_id
        )
        return

    state, auto = _store_receipt(message, payment_id)
    _receipt_reply(message.chat.id, state, auto, "افزایش حجم")


# ============================================================
# APPLY MANUAL RENEW/INCREASE — بعد از تأیید (ادمین یا خودکار) صدا زده می‌شود
# ============================================================

def apply_manual_renew_or_increase(payment):
    service = db_execute("""
    SELECT services.*, plans.panel_id AS panel_id, plans.duration AS plan_duration
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.id=?
    """, (payment["target_service_id"],), fetchone=True)

    if not service:
        return False, "سرویس پیدا نشد"

    user = db_execute(
        "SELECT * FROM users WHERE id=?",
        (payment["user_id"],),
        fetchone=True
    )

    panel = _get_panel(service["panel_id"])
    if not panel or not service["username"]:
        return False, "اطلاعات پنل این سرویس ناقص است"

    if payment["type"] == "renew":
        result = pasarguard_apply_renewal(
            panel, service["username"], payment["extra_volume"], payment["extra_days"]
        )
        if not result.get("success"):
            return False, f"خطای پنل: {result.get('error')}"

        new_total_volume = round(result["data_limit_gb"], 2)
        new_expiry = datetime.utcfromtimestamp(result["expire"]).strftime("%Y-%m-%d %H:%M:%S")
        new_total_duration = _next_total_duration(service, payment["extra_days"])

        db_execute("""
        UPDATE services
        SET volume=?, expires_at=?, status='active', updated_at=?, total_duration_days=?
        WHERE id=?
        """, (new_total_volume, new_expiry, now(), new_total_duration, service["id"]))

        remaining_after = round(max(0, new_total_volume - service["used_volume"]), 2)

        if user:
            bot.send_message(
                user["telegram_id"],
                f"🎉 <b>تمدید سرویس تأیید شد!</b>\n\n"
                f"📦 برچسب جدید سرویس: <code>{new_total_volume}GB {new_total_duration}روزه</code>\n"
                f"📊 باقیمانده فعلی: <code>{remaining_after} GB</code>\n"
                f"📅 تاریخ انقضای جدید: <code>{new_expiry}</code>",
                parse_mode="HTML"
            )
        return True, "renewed"

    if payment["type"] == "increase":
        result = pasarguard_apply_renewal(
            panel, service["username"], payment["extra_volume"], payment["extra_days"]
        )
        if not result.get("success"):
            return False, f"خطای پنل: {result.get('error')}"

        new_total_volume = round(result["data_limit_gb"], 2)
        new_expiry = datetime.utcfromtimestamp(result["expire"]).strftime("%Y-%m-%d %H:%M:%S")
        new_total_duration = _next_total_duration(service, payment["extra_days"])

        db_execute("""
        UPDATE services
        SET volume=?, expires_at=?, status='active', updated_at=?, total_duration_days=?
        WHERE id=?
        """, (new_total_volume, new_expiry, now(), new_total_duration, service["id"]))

        remaining_after = round(max(0, new_total_volume - service["used_volume"]), 2)

        if user:
            bot.send_message(
                user["telegram_id"],
                f"🎉 <b>افزایش حجم تأیید شد!</b>\n\n"
                f"📦 برچسب جدید سرویس: <code>{new_total_volume}GB {new_total_duration}روزه</code>\n"
                f"📊 باقیمانده فعلی: <code>{remaining_after} GB</code>\n"
                f"📅 تاریخ انقضای جدید: <code>{new_expiry}</code>",
                parse_mode="HTML"
            )
        return True, "increased"

    return False, "نوع پرداخت نامعتبر"


# ==================== handlers_license ====================
# ============================================================
# handlers_license.py
# فعلاً غیرفعال — بعداً کامل پیاده‌سازی میشه.
# فقط یه پیام «در دسترس نیست» با دکمه‌ی بازگشت به منوی اصلی.
# ============================================================

from telebot import types

from config import bot
import core as cc


@bot.message_handler(func=lambda m: m.text == "🎫 خرید لایسنس ربات")
def license_not_available(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))

    cc.show(
        message.chat.id,
        "🚧 <b>این قسمت فعلاً در دسترس نیست.</b>\n\n"
        "به‌زودی فعال می‌شود.",
        reply_markup=kb
    )


# ==================== handlers_support ====================
# ============================================================
# handlers_support.py
# پشتیبانی و تیکت‌های کاربر + پنل مدیریت کامل پشتیبانی برای ادمین
# ============================================================

import html
from datetime import datetime

from telebot import types

from config import bot, SUPER_ADMIN_ID
from core import db_execute, get_setting, now
from core import get_user, is_admin, internal_user_id
from core import user_keyboard, admin_keyboard
import core as cc


def is_support_staff(tg_id):
    """
    هم ادمین‌های ثبت‌شده در جدول admins، هم SUPER_ADMIN_ID
    (که ممکن است در آن جدول ثبت نشده باشد) دسترسی مدیریت
    پشتیبانی دارند.
    """
    if SUPER_ADMIN_ID and str(tg_id) == str(SUPER_ADMIN_ID):
        return True
    return is_admin(tg_id)


STATUS_LABELS = {
    "open": "🟢 باز (منتظر پاسخ)",
    "answered": "💬 پاسخ داده‌شده",
    "closed": "🔒 بسته‌شده",
}

PAGE_SIZE = 15


def esc(text):
    return html.escape(text or "")


def get_owner_telegram_id(internal_id):
    row = db_execute("SELECT telegram_id FROM users WHERE id=?", (internal_id,), fetchone=True)
    return row["telegram_id"] if row else None


def get_ticket(ticket_id):
    return db_execute("SELECT * FROM tickets WHERE id=?", (ticket_id,), fetchone=True)


def get_ticket_messages(ticket_id):
    return db_execute("""
    SELECT * FROM ticket_messages
    WHERE ticket_id=?
    ORDER BY id ASC
    """, (ticket_id,), fetchall=True) or []


def touch_ticket(ticket_id, status=None):
    if status:
        db_execute("UPDATE tickets SET status=?, updated_at=? WHERE id=?", (status, now(), ticket_id))
    else:
        db_execute("UPDATE tickets SET updated_at=? WHERE id=?", (now(), ticket_id))


def add_message(ticket_id, sender_telegram_id, text):
    db_execute("""
    INSERT INTO ticket_messages
    (ticket_id, sender_id, message, created_at)
    VALUES (?, ?, ?, ?)
    """, (ticket_id, sender_telegram_id, text or "", now()))


def render(chat_id, text, kb, message_id=None, key="main"):
    """
    یه پیامِ «صفحه‌ی فعلی» رو نشون می‌ده: اگه message_id داده بشه همون
    پیام ادیت میشه (مسیر معمول کلیک روی دکمه‌های inline)، وگرنه (یا اگه
    ادیت شکست بخوره) پیام تازه‌ای با cc.show فرستاده میشه که صفحه‌ی
    قبلیِ همین کلید (کاربر یا ادمین) رو خودش پاک می‌کنه.
    برمی‌گردونه: آیدیِ پیامِ صفحه (برای رجیستر مرحله‌ی بعد لازم نیست،
    ولی برای reask کردن رو همون پیام به‌کار میاد).
    """
    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb)
            return message_id
        except Exception:
            pass
    sent = cc.show(chat_id, text, key=key, reply_markup=kb)
    return sent.message_id if sent else None


def relative_time(dt_str):
    """تبدیل تاریخ ذخیره‌شده به زمان نسبی مثل '۲ ساعت پیش'."""
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return dt_str or "-"
    diff = datetime.utcnow() - dt
    seconds = diff.total_seconds()
    if seconds < 60:
        return "چند لحظه پیش"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes} دقیقه پیش"
    hours = int(seconds // 3600)
    if hours < 24:
        return f"{hours} ساعت پیش"
    days = int(seconds // 86400)
    if days == 1:
        return "دیروز"
    if days < 7:
        return f"{days} روز پیش"
    return dt.strftime("%Y-%m-%d")


def hours_since(dt_str):
    try:
        dt = datetime.strptime(dt_str, "%Y-%m-%d %H:%M:%S")
    except Exception:
        return 0
    return (datetime.utcnow() - dt).total_seconds() / 3600


def last_message_preview(ticket_id, limit=40):
    row = db_execute("""
    SELECT message FROM ticket_messages
    WHERE ticket_id=?
    ORDER BY id DESC LIMIT 1
    """, (ticket_id,), fetchone=True)
    if not row or not row["message"]:
        return "-"
    text = row["message"].strip().replace("\n", " ")
    return text[:limit] + ("…" if len(text) > limit else "")


# ============================================================
# ============  USER SIDE  ===================================
# ============================================================

# نکته مهم: این دکمه («🎧 پشتیبانی») فقط توی منوی کاربر وجود داره.
# قبلاً بر اساس نقش کاربر (ادمین/غیرادمین) تصمیم می‌گرفت کدوم فلو
# اجرا بشه، که باعث می‌شد سوپرادمین وقتی از طریق «🏠 منوی کاربر»
# وارد منوی کاربر می‌شه و این دکمه رو می‌زنه، به‌جای فرم ثبت تیکت،
# پنل مدیریت پشتیبانی براش باز بشه. حالا این دکمه همیشه (برای هرکسی
# که می‌زندش، حتی سوپرادمین) فرم کاربر رو باز می‌کنه.
@bot.message_handler(func=lambda m: m.text == "🎧 پشتیبانی")
def user_support_entry(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    render_user_menu(message.chat.id)


def render_user_menu(chat_id, message_id=None):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🎫 تیکت جدید", callback_data="sup:new"))
    kb.add(types.InlineKeyboardButton("📂 تیکت‌های من", callback_data="sup:mine"))

    support_username = get_setting("support_username", "").strip()
    if support_username:
        username = support_username[1:] if support_username.startswith("@") else support_username
        kb.add(types.InlineKeyboardButton("👨‍💻 ارتباط مستقیم", url=f"https://t.me/{username}"))

    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="sup:back_main"))

    render(
        chat_id,
        "🆘 <b>مرکز پشتیبانی</b>\n\n"
        "برای ارتباط با پشتیبانی تیکت ایجاد کن یا تیکت‌های قبلیت رو ببین.",
        kb,
        message_id,
        key="main"
    )


@bot.callback_query_handler(func=lambda call: call.data == "sup:back_main")
def sup_back_main(call):
    bot.answer_callback_query(call.id)
    cc.show(call.message.chat.id, "🏠 بازگشت به منوی اصلی", key="main", reply_markup=user_keyboard())


@bot.callback_query_handler(func=lambda call: call.data == "sup:menu")
def sup_menu_cb(call):
    bot.answer_callback_query(call.id)
    render_user_menu(call.message.chat.id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data == "sup:new")
def sup_new(call):
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="sup:cancel_new"))

    render(
        chat_id,
        "🎫 <b>تیکت جدید</b>\n\nموضوع یا متن مشکل خودت رو بنویس و بفرست:",
        kb,
        call.message.message_id,
        key="main"
    )
    bot.register_next_step_handler_by_chat_id(chat_id, create_ticket)


@bot.callback_query_handler(func=lambda call: call.data == "sup:cancel_new")
def sup_cancel_new(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    render_user_menu(call.message.chat.id, call.message.message_id)


def create_ticket(message):
    chat_id = message.chat.id
    cc.drop(message)  # متن تیکتی که کاربر تایپ کرده پاک بشه

    if not (message.text or "").strip():
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="sup:cancel_new"))
        msg_id = render(chat_id, "❌ متن خالیه. یه توضیح برای مشکلت بفرست:", kb, cc.get_screen(chat_id, "main"), key="main")
        bot.register_next_step_handler_by_chat_id(chat_id, create_ticket)
        return

    user_id = internal_user_id(message.from_user.id)

    db_execute("""
    INSERT INTO tickets
    (user_id, subject, status, created_at, updated_at)
    VALUES (?, ?, 'open', ?, ?)
    """, (user_id, message.text[:60], now(), now()))

    ticket = db_execute("""
    SELECT * FROM tickets
    WHERE user_id=?
    ORDER BY id DESC LIMIT 1
    """, (user_id,), fetchone=True)

    add_message(ticket["id"], message.from_user.id, message.text)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به پشتیبانی", callback_data="sup:menu"))

    render(
        chat_id,
        f"✅ تیکت <b>#{ticket['id']}</b> ثبت شد.\n\n"
        "پشتیبانی به‌زودی پاسخ می‌ده. جواب همینجا برات ارسال میشه.",
        kb,
        cc.get_screen(chat_id, "main"),
        key="main"
    )

    # طبق درخواست، دیگه برای هر تیکت جدید پیام جدا تو چت سوپرادمین
    # فرستاده نمی‌شه؛ تیکت‌های جدید فقط از داخل «🎫 مدیریت تیکت‌ها» دیده میشن.


@bot.callback_query_handler(func=lambda call: call.data == "sup:mine")
def sup_mine(call):
    bot.answer_callback_query(call.id)
    render_user_ticket_list(call.from_user.id, call.message.chat.id, call.message.message_id)


def render_user_ticket_list(from_telegram_id, chat_id, message_id=None):
    user_id = internal_user_id(from_telegram_id)

    tickets = db_execute("""
    SELECT * FROM tickets
    WHERE user_id=?
    ORDER BY id DESC
    LIMIT 20
    """, (user_id,), fetchall=True)

    kb = types.InlineKeyboardMarkup()

    if not tickets:
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="sup:menu"))
        render(chat_id, "📭 هنوز تیکتی ثبت نکردی.", kb, message_id, key="main")
        return

    for t in tickets:
        label = f"#{t['id']} · {t['subject'][:25]} · {STATUS_LABELS.get(t['status'], t['status'])}"
        kb.add(types.InlineKeyboardButton(label, callback_data=f"sup:view:{t['id']}"))

    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="sup:menu"))

    render(chat_id, "📂 <b>تیکت‌های من</b>\n\nروی هرکدوم بزن تا مکالمه رو ببینی:", kb, message_id, key="main")


@bot.callback_query_handler(func=lambda call: call.data.startswith("sup:view:"))
def sup_view(call):
    ticket_id = int(call.data.split(":")[2])
    ticket = get_ticket(ticket_id)

    if not ticket:
        bot.answer_callback_query(call.id, "❌ تیکت پیدا نشد.", show_alert=True)
        return

    owner_id = internal_user_id(call.from_user.id)
    if ticket["user_id"] != owner_id:
        bot.answer_callback_query(call.id, "❌ این تیکت متعلق به شما نیست.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    render_user_ticket_view(ticket_id, call.message.chat.id, call.message.message_id)


def render_user_ticket_view(ticket_id, chat_id, message_id=None):
    ticket = get_ticket(ticket_id)
    if not ticket:
        return

    owner_tg_id = get_owner_telegram_id(ticket["user_id"])
    messages = get_ticket_messages(ticket_id)

    lines = [
        f"🎫 <b>تیکت #{ticket['id']}</b> — {STATUS_LABELS.get(ticket['status'], ticket['status'])}\n"
    ]

    for m in messages[-15:]:
        sender = "👤 شما" if str(m["sender_id"]) == str(owner_tg_id) else "👨‍💻 پشتیبانی"
        lines.append(f"{sender}:\n{esc(m['message'])}\n")

    kb = types.InlineKeyboardMarkup()

    if ticket["status"] != "closed":
        kb.add(types.InlineKeyboardButton("✍️ ارسال پیام جدید", callback_data=f"sup:reply:{ticket_id}"))
    else:
        kb.add(types.InlineKeyboardButton("🔒 این تیکت بسته شده — تیکت جدید بزن", callback_data="sup:new"))

    kb.add(types.InlineKeyboardButton("🔙 بازگشت به لیست", callback_data="sup:mine"))

    render(chat_id, "\n".join(lines), kb, message_id, key="main")


@bot.callback_query_handler(func=lambda call: call.data.startswith("sup:reply:"))
def sup_reply_start(call):
    ticket_id = int(call.data.split(":")[2])
    ticket = get_ticket(ticket_id)

    if not ticket or ticket["status"] == "closed":
        bot.answer_callback_query(call.id, "❌ این تیکت دیگه باز نیست.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"sup:view:{ticket_id}"))

    render(chat_id, f"✍️ پیامت رو برای تیکت #{ticket_id} بفرست:", kb, call.message.message_id, key="main")
    bot.register_next_step_handler_by_chat_id(chat_id, user_reply_save, ticket_id)


def user_reply_save(message, ticket_id):
    chat_id = message.chat.id
    cc.drop(message)  # پیامی که کاربر تایپ کرده پاک بشه

    if not (message.text or "").strip():
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"sup:view:{ticket_id}"))
        render(chat_id, "❌ متن خالیه. دوباره بفرست:", kb, cc.get_screen(chat_id, "main"), key="main")
        bot.register_next_step_handler_by_chat_id(chat_id, user_reply_save, ticket_id)
        return

    ticket = get_ticket(ticket_id)
    if not ticket:
        cc.show(chat_id, "❌ این تیکت دیگه وجود نداره.", key="main")
        return

    add_message(ticket_id, message.from_user.id, message.text)
    touch_ticket(ticket_id, status="open")  # منتظر پاسخ پشتیبانی

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به تیکت", callback_data=f"sup:view:{ticket_id}"))
    render(chat_id, "✅ پیامت ارسال شد.", kb, cc.get_screen(chat_id, "main"), key="main")

    # همینطور برای پیام جدید داخل یه تیکت باز: دیگه پیام جدا به
    # سوپرادمین فرستاده نمی‌شه، فقط تو پنل مدیریت تیکت‌ها دیده میشه.


# ============================================================
# ============  ADMIN SIDE  ===================================
# ============================================================

# این دکمه («🎫 مدیریت تیکت‌ها») فقط توی منوی سوپرادمین هست
# (جدا از دکمه‌ی «🎧 پشتیبانی» که مخصوص کاربرهاست) — برای همین
# دیگه نیازی به چک نقش رو متن دکمه نیست، خود دکمه فقط تو کیبورد
# ادمین وجود داره. با این حال چک is_support_staff رو برای امنیت
# بیشتر نگه می‌داریم (اگه یه‌جای دیگه هم صدا زده بشه).
@bot.message_handler(func=lambda m: m.text == "🎫 مدیریت تیکت‌ها" and is_support_staff(m.from_user.id))
def admin_support_entry(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    render_admin_menu(message.chat.id)


def render_admin_menu(chat_id, message_id=None):
    open_count = db_execute(
        "SELECT COUNT(*) c FROM tickets WHERE status='open'", fetchone=True
    )["c"]
    answered_count = db_execute(
        "SELECT COUNT(*) c FROM tickets WHERE status='answered'", fetchone=True
    )["c"]
    closed_count = db_execute(
        "SELECT COUNT(*) c FROM tickets WHERE status='closed'", fetchone=True
    )["c"]

    # قدیمی‌ترین تیکت باز که هنوز جواب نگرفته (برای هشدار)
    oldest_open = db_execute("""
    SELECT updated_at FROM tickets WHERE status='open'
    ORDER BY updated_at ASC LIMIT 1
    """, fetchone=True)

    warning = ""
    if oldest_open:
        hrs = hours_since(oldest_open["updated_at"])
        if hrs >= 24:
            warning = f"\n🚨 یه تیکت بیش از {int(hrs // 24)} روزه بی‌پاسخ مونده!"
        elif hrs >= 3:
            warning = f"\n⏰ یه تیکت {int(hrs)} ساعته بی‌پاسخ مونده."

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton(f"🟢 نیاز به پاسخ ({open_count})", callback_data="asup:list:open:0"))
    kb.add(types.InlineKeyboardButton(f"💬 پاسخ‌داده‌شده ({answered_count})", callback_data="asup:list:answered:0"))
    kb.add(types.InlineKeyboardButton(f"🔒 بسته‌شده ({closed_count})", callback_data="asup:list:closed:0"))
    kb.add(types.InlineKeyboardButton("📁 همه تیکت‌ها", callback_data="asup:list:all:0"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="asup:back_main"))

    render(
        chat_id,
        "🛠 <b>مدیریت پشتیبانی</b>\n\n"
        f"🟢 نیاز به پاسخ: <b>{open_count}</b>\n"
        f"💬 پاسخ‌داده‌شده: <b>{answered_count}</b>\n"
        f"🔒 بسته‌شده: <b>{closed_count}</b>"
        f"{warning}",
        kb, message_id, key="admin_menu"
    )


@bot.callback_query_handler(func=lambda call: call.data == "asup:back_main")
def asup_back_main(call):
    if not is_support_staff(call.from_user.id):
        return
    bot.answer_callback_query(call.id)
    cc.show(call.message.chat.id, "🏠 بازگشت به منوی اصلی", key="admin_menu", reply_markup=admin_keyboard())


@bot.callback_query_handler(func=lambda call: call.data == "asup:menu")
def asup_menu_cb(call):
    if not is_support_staff(call.from_user.id):
        return
    bot.answer_callback_query(call.id)
    render_admin_menu(call.message.chat.id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("asup:list:"))
def asup_list(call):
    if not is_support_staff(call.from_user.id):
        return

    parts = call.data.split(":")
    scope = parts[2]
    page = int(parts[3]) if len(parts) > 3 else 0
    bot.answer_callback_query(call.id)
    render_admin_ticket_list(scope, page, call.message.chat.id, call.message.message_id)


TICKET_PAGE_SIZE = 6


def render_admin_ticket_list(scope, page, chat_id, message_id=None):
    scope_titles = {
        "open": "🟢 تیکت‌های نیازمند پاسخ",
        "answered": "💬 تیکت‌های پاسخ‌داده‌شده",
        "closed": "🔒 تیکت‌های بسته‌شده",
        "all": "📁 همه تیکت‌ها",
    }
    title = scope_titles.get(scope, "تیکت‌ها")

    where = "" if scope == "all" else "WHERE status=?"
    params = () if scope == "all" else (scope,)

    total = db_execute(f"SELECT COUNT(*) c FROM tickets {where}", params, fetchone=True)["c"]

    offset = page * TICKET_PAGE_SIZE
    tickets = db_execute(f"""
    SELECT * FROM tickets {where}
    ORDER BY
        CASE status WHEN 'open' THEN 0 WHEN 'answered' THEN 1 ELSE 2 END,
        updated_at ASC
    LIMIT ? OFFSET ?
    """, params + (TICKET_PAGE_SIZE, offset), fetchall=True) or []

    kb = types.InlineKeyboardMarkup()

    if not tickets:
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="asup:menu"))
        render(chat_id, f"{title}\n\n📭 موردی پیدا نشد.", kb, message_id, key="admin_menu")
        return

    for t in tickets:
        preview = last_message_preview(t["id"], limit=25)
        overdue = ""
        if t["status"] == "open" and hours_since(t["updated_at"]) >= 3:
            overdue = "⏰ "
        label = f"{overdue}#{t['id']} · {preview} · {relative_time(t['updated_at'])}"
        kb.add(types.InlineKeyboardButton(label[:64], callback_data=f"asup:view:{t['id']}:{scope}:{page}"))

    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ قبلی", callback_data=f"asup:list:{scope}:{page-1}"))
    if offset + TICKET_PAGE_SIZE < total:
        nav.append(types.InlineKeyboardButton("بعدی ➡️", callback_data=f"asup:list:{scope}:{page+1}"))
    if nav:
        kb.row(*nav)

    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منو", callback_data="asup:menu"))

    render(chat_id, f"{title}\n\n{total} مورد، صفحه {page+1}", kb, message_id, key="admin_menu")


@bot.callback_query_handler(func=lambda call: call.data.startswith("asup:view:"))
def asup_view(call):
    if not is_support_staff(call.from_user.id):
        return

    parts = call.data.split(":")
    ticket_id = int(parts[2])
    scope = parts[3] if len(parts) > 3 else "open"
    page = parts[4] if len(parts) > 4 else "0"
    bot.answer_callback_query(call.id)
    render_admin_ticket_view(ticket_id, call.message.chat.id, call.message.message_id, scope, page)


def render_admin_ticket_view(ticket_id, chat_id, message_id=None, scope="open", page="0"):
    ticket = get_ticket(ticket_id)
    if not ticket:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="asup:menu"))
        render(chat_id, "❌ تیکت پیدا نشد.", kb, message_id, key="admin_menu")
        return

    owner_tg_id = get_owner_telegram_id(ticket["user_id"])
    messages = get_ticket_messages(ticket_id)

    lines = [
        f"🎫 <b>تیکت #{ticket['id']}</b> — {STATUS_LABELS.get(ticket['status'], ticket['status'])}\n"
        f"👤 Telegram ID: <code>{owner_tg_id}</code>\n"
        f"🕒 آخرین فعالیت: {relative_time(ticket['updated_at'])}\n"
    ]

    for m in messages[-15:]:
        sender = "👤 کاربر" if str(m["sender_id"]) == str(owner_tg_id) else "👨‍💻 شما"
        lines.append(f"{sender}:\n{esc(m['message'])}\n")

    kb = types.InlineKeyboardMarkup()

    if ticket["status"] != "closed":
        kb.row(
            types.InlineKeyboardButton("✍️ پاسخ", callback_data=f"asup:reply:{ticket_id}:{scope}:{page}"),
            types.InlineKeyboardButton("🔒 بستن تیکت", callback_data=f"asup:close:{ticket_id}:{scope}:{page}"),
        )
    else:
        kb.add(types.InlineKeyboardButton("🔓 بازگشایی تیکت", callback_data=f"asup:reopen:{ticket_id}:{scope}:{page}"))

    kb.add(types.InlineKeyboardButton("🔙 بازگشت به لیست", callback_data=f"asup:list:{scope}:{page}"))

    render(chat_id, "\n".join(lines), kb, message_id, key="admin_menu")


@bot.callback_query_handler(func=lambda call: call.data.startswith("asup:reply:"))
def asup_reply_start(call):
    if not is_support_staff(call.from_user.id):
        return

    parts = call.data.split(":")
    ticket_id = int(parts[2])
    scope = parts[3] if len(parts) > 3 else "open"
    page = parts[4] if len(parts) > 4 else "0"
    ticket = get_ticket(ticket_id)

    if not ticket:
        bot.answer_callback_query(call.id, "❌ تیکت پیدا نشد.", show_alert=True)
        return

    if ticket["status"] == "closed":
        bot.answer_callback_query(call.id, "❌ این تیکت بسته شده. اول بازش کن.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"asup:view:{ticket_id}:{scope}:{page}"))

    render(chat_id, f"✍️ پاسخت رو برای تیکت #{ticket_id} بنویس و بفرست:", kb, call.message.message_id, key="admin_menu")
    bot.register_next_step_handler_by_chat_id(chat_id, admin_reply_save, ticket_id, scope, page)


def admin_reply_save(message, ticket_id, scope="open", page="0"):
    chat_id = message.chat.id
    cc.drop(message)  # پاسخی که ادمین تایپ کرده پاک بشه

    if not (message.text or "").strip():
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=f"asup:view:{ticket_id}:{scope}:{page}"))
        render(chat_id, "❌ متن خالیه. دوباره بفرست:", kb, cc.get_screen(chat_id, "admin_menu"), key="admin_menu")
        bot.register_next_step_handler_by_chat_id(chat_id, admin_reply_save, ticket_id, scope, page)
        return

    ticket = get_ticket(ticket_id)
    if not ticket:
        cc.show(chat_id, "❌ این تیکت دیگه وجود نداره.", key="admin_menu")
        return

    add_message(ticket_id, message.from_user.id, message.text)
    touch_ticket(ticket_id, status="answered")

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به تیکت", callback_data=f"asup:view:{ticket_id}:{scope}:{page}"))
    render(chat_id, "✅ پاسخ ارسال شد.", kb, cc.get_screen(chat_id, "admin_menu"), key="admin_menu")

    owner_tg_id = get_owner_telegram_id(ticket["user_id"])
    if owner_tg_id:
        ukb = types.InlineKeyboardMarkup()
        ukb.add(types.InlineKeyboardButton("📂 مشاهده تیکت", callback_data=f"sup:view:{ticket_id}"))
        try:
            # این اعلان تو چتِ کاربره، نه ادمین؛ خارج از فلوی صفحه‌ی
            # فعلیِ کاربره پس دست‌نخورده (بدون ردیابی) باقی می‌مونه.
            bot.send_message(
                owner_tg_id,
                f"💬 <b>پاسخ جدید برای تیکت #{ticket_id}</b>\n\n{esc(message.text)}",
                reply_markup=ukb
            )
        except Exception:
            pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("asup:close:"))
def asup_close(call):
    if not is_support_staff(call.from_user.id):
        return

    parts = call.data.split(":")
    ticket_id = int(parts[2])
    scope = parts[3] if len(parts) > 3 else "open"
    page = parts[4] if len(parts) > 4 else "0"
    touch_ticket(ticket_id, status="closed")

    bot.answer_callback_query(call.id, "🔒 تیکت بسته شد.")
    render_admin_ticket_view(ticket_id, call.message.chat.id, call.message.message_id, scope, page)

    ticket = get_ticket(ticket_id)
    owner_tg_id = get_owner_telegram_id(ticket["user_id"]) if ticket else None
    if owner_tg_id:
        try:
            bot.send_message(owner_tg_id, f"🔒 تیکت #{ticket_id} توسط پشتیبانی بسته شد.")
        except Exception:
            pass


@bot.callback_query_handler(func=lambda call: call.data.startswith("asup:reopen:"))
def asup_reopen(call):
    if not is_support_staff(call.from_user.id):
        return

    parts = call.data.split(":")
    ticket_id = int(parts[2])
    scope = parts[3] if len(parts) > 3 else "open"
    page = parts[4] if len(parts) > 4 else "0"
    touch_ticket(ticket_id, status="open")

    bot.answer_callback_query(call.id, "🔓 تیکت بازگشایی شد.")
    render_admin_ticket_view(ticket_id, call.message.chat.id, call.message.message_id, scope, page)


# ==================== handlers_misc ====================
# ============================================================
# handlers_misc.py
# راهنما و حساب کاربری
# ============================================================

from telebot import types

from config import bot
from core import get_user
import core as cc


def _home_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


@bot.message_handler(func=lambda m: m.text == "📖 راهنما")
def guide(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    cc.show(
        message.chat.id,
        "📚 <b>راهنمای VirangarVPN</b>\n\n"
        "🛒 خرید VPN\n"
        "از بخش خرید، پلن موردنظر را انتخاب کنید.\n\n"
        "🔐 سرویس‌های من\n"
        "مشاهده و مدیریت سرویس‌های فعال.\n\n"
        "👛 کیف پول\n"
        "شارژ حساب و مشاهده تراکنش‌ها.\n\n"
        "🤝 نمایندگی\n"
        "مدیریت پنل و کاربران نمایندگی.\n\n"
        "🎧 پشتیبانی\n"
        "ایجاد و پیگیری تیکت.",
        reply_markup=_home_markup()
    )


@bot.message_handler(func=lambda m: m.text == "👤 حساب کاربری")
def account(message):
    cc.drop(message)  # پیام دکمه‌ی منو پاک بشه
    user = get_user(message.from_user.id)

    username = f"@{user['username']}" if user and user["username"] else "بدون یوزرنیم"

    cc.show(
        message.chat.id,
        "🪪 <b>حساب کاربری شما</b>\n"
        "━━━━━━━━━━━━━━━\n\n"
        f"🆔 آیدی عددی: <code>{message.from_user.id}</code>\n"
        f"👤 نام کاربری: {username}\n"
        f"💰 موجودی کیف پول: <b>{user['balance']:,}</b> تومان\n"
        f"📅 تاریخ عضویت: {user['created_at']}\n\n"
        "✨ برای شارژ کیف پول از منوی اصلی وارد بخش «👛 کیف پول» شو.",
        reply_markup=_home_markup()
    )
