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
#   - [ظاهر جدید] لیست پنل‌ها شماره‌دار، و پلن‌ها به‌صورت جدول
#     مونواسپیس (گیگ / تومان / مدت) با دکمه‌های شماره
# ============================================================
import re
from datetime import datetime

from telebot import types
from config import bot
from database import db_execute, get_setting
from models import internal_user_id, get_user, is_superadmin
from force_join import force_join_ok, MENU_SHORTCUTS
from keyboards import force_join_markup, user_keyboard
from pasarguard_api import (
    pasarguard_get_user_usage,
    pasarguard_delete_service,
    pasarguard_username_exists,
)
import chat_clean as cc

USERNAME_PREFIX = "virangarvpn."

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


# ============================================================
# STYLE HELPERS — ظاهر شماره‌دار و جدول پلن‌ها
# ============================================================

NUM_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]
RLM = "\u200f"
LRM = "\u200e"
LINE = "━━━━━━━━━━━━━━"


def _num_label(i):
    """i از 1 شروع میشه؛ بعد از 10 عدد ساده نشون داده میشه."""
    return NUM_EMOJI[i - 1] if i <= len(NUM_EMOJI) else str(i)


def _duration_label(days):
    """مضرب ۳۰ روز → «N ماهه»، غیر از اون → «N روز»."""
    days = int(days)
    if days >= 30 and days % 30 == 0:
        return f"{days // 30} ماهه"
    return f"{days} روز"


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
    kb = types.InlineKeyboardMarkup(row_width=3)
    kb.add(*[
        types.InlineKeyboardButton(
            _num_label(i), callback_data=f"buypanel:{panel['id']}"
        )
        for i, panel in enumerate(panels, 1)
    ])
    kb.row(
        types.InlineKeyboardButton("🏠 بازگشت به منوی اصلی", callback_data="go_home")
    )
    return kb, panels


def panels_text(panels):
    lines = ["🖥 <b>انتخاب پنل</b>", LINE]
    for i, panel in enumerate(panels, 1):
        lines.append(f"{RLM}{_num_label(i)}  {panel['name']}")
    lines += [LINE, "👇 شماره‌ی پنل رو انتخاب کن"]
    return "\n".join(lines)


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
    new_id = _screen(chat_id, panels_text(panels), kb, message_id)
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
    kb = types.InlineKeyboardMarkup(row_width=3)
    kb.add(*[
        types.InlineKeyboardButton(
            _num_label(i), callback_data=f"buyplan:{plan['id']}"
        )
        for i, plan in enumerate(plans, 1)
    ])
    kb.row(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="buy_back_home")
    )
    return kb, plans


def plans_text(panel, plans):
    rows = [
        (str(i), str(p["volume"]), f"{p['price']:,}", _duration_label(p["duration"]))
        for i, p in enumerate(plans, 1)
    ]
    w0 = max(len(r[0]) for r in rows)
    w1 = max(len(r[1]) for r in rows)
    w2 = max(len(r[2]) for r in rows)

    table = [
        f"{LRM}{n.rjust(w0)}   {gb.rjust(w1)} گیگ   {price.rjust(w2)} تومان   {LRM}{dur}"
        for n, gb, price, dur in rows
    ]

    return (
        f"⚡ <b>{panel['name']}</b>\n"
        f"{LINE}\n"
        f"<pre>{chr(10).join(table)}</pre>\n"
        "👇 شماره‌ی پلن رو انتخاب کن"
    )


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
            plans_text(panel, plans),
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
        f"نام نهایی به‌صورت <code>{USERNAME_PREFIX}nameshoma</code> ساخته می‌شود.\n"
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

    username = f"{USERNAME_PREFIX}{raw}"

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


def _safe_get(row, key, default=None):
    try:
        value = row[key]
    except (KeyError, IndexError):
        return default
    return value if value is not None else default


def service_label(service):
    if not service["plan_id"]:
        return "🎁 سرویس تست"

    volume = service["volume"]
    total_duration = _safe_get(service, "total_duration_days")

    if total_duration is None:
        total_duration = _safe_get(service, "plan_duration", 0)

    return f"{volume}GB {total_duration}روزه"


def _services_list_keyboard(services):
    kb = types.InlineKeyboardMarkup()
    for service in services:
        status_icon = "🟢" if service["status"] == "active" else "🔴"
        remaining_days = days_left(service["expires_at"])
        days_str = f" | {remaining_days} روز مانده" if remaining_days is not None else ""

        kb.add(
            types.InlineKeyboardButton(
                f"{status_icon} {service_label(service)}{days_str}",
                callback_data=f"service:{service['id']}"
            )
        )
    kb.add(
        types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home")
    )
    return kb


def _get_user_services(telegram_id):
    user_id = internal_user_id(telegram_id)
    return db_execute("""
    SELECT services.*, plans.name AS plan_name, plans.duration AS plan_duration
    FROM services
    LEFT JOIN plans ON plans.id=services.plan_id
    WHERE services.user_id=?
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


@bot.message_handler(func=lambda m: m.text == "🛡 سرویس‌های من")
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
        "🛡 <b>سرویس‌های من</b>\n\n"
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
        "🛡 <b>سرویس‌های من</b>\n\n"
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

    service = db_execute("""
    SELECT services.*, plans.name AS plan_name, plans.panel_id AS panel_id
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
        usage = pasarguard_get_user_usage(panel, service["username"])
        if usage.get("success"):
            used_volume = round(usage["used_gb"], 2)
            if usage.get("data_limit_gb"):
                total_volume = round(usage["data_limit_gb"], 2)
            db_execute(
                "UPDATE services SET used_volume=?, volume=? WHERE id=?",
                (used_volume, total_volume, service_id)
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
        f"🛡 <b>{service_label(service)}</b>\n\n"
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
    SELECT services.*, plans.panel_id AS panel_id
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
        result = pasarguard_delete_service(panel, service["username"])
        if not result.get("success"):
            panel_warning = (
                f"\n\n⚠️ توجه: حذف از پنل انجام نشد ({result.get('error')})."
                "\nاحتمالاً این سرویس از قبل روی پنل وجود نداشته است."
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
        f"🛡 <b>سرویس‌های من</b>\n\n"
        f"یکی از سرویس‌های زیر را انتخاب کن:{panel_warning}",
        call.message.chat.id,
        call.message.message_id,
        reply_markup=kb,
        parse_mode="HTML"
    )
