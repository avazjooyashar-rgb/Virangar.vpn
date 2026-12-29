from core import _ibtn, GREEN, dc_off, dc_has_codes, dc_find, dc_used, DC_ASK, DC_NO
from core import with_discount, dc_price, dc_link
# ==================== auto_confirm ====================
# ============================================================
# auto_confirm.py  (نسخه‌ی کامل با فاکتور مشترک ریالی)
# تایید خودکار کارت‌به‌کارت با پیامک بانک (مبلغ یکتا)
# داخل همون پروسس ربات اجرا میشه (thread) تا SQLite قفل نشه.
#
# متغیرهای محیطی:
#   export SMS_TOKEN="یک-رشته-تصادفی-طولانی"
#   export PUBLIC_BASE_URL="https://your-domain.com"   (آدرس عمومی پشت nginx/HTTPS)
#   export BANK_ACCOUNT="شماره حسابی که توی پیامک بانک میاد"
#   export BANK_SENDER="ResalatBank"                   (اختیاری، پیش‌فرض همینه)
#   export SMS_PORT="8765"                             (اختیاری؛ پورت داخلی سرور پیامک، پیش‌فرض ۸۷۶۵)
#
# استفاده:
#   1) موقع بالا آمدن ربات، قبل از infinity_polling:  start_sms_server()
#   2) توی فلوی خرید کارت‌به‌کارت:  amount = prepare_card_payment(payment_id, base_toman)
#        - None  => حالت دستی (عکس فیش)
#        - عدد   => مبلغ یکتا به «تومان» (به کاربر باید به «ریال» = عدد×۱۰ نشون داده بشه)
#   3) فاکتور آماده:  invoice_text(...) و invoice_kb(...)  (همه‌ی بخش‌ها از همین استفاده می‌کنن)
#   4) ادمین با دستور /autocard پنل روشن/خاموش رو می‌بینه
#
# تغییرات این نسخه:
#   - invoice_text / invoice_kb: فاکتور مشترک ریالی برای همه‌ی بخش‌ها
#   - هندلر دکمه‌های «ارسال دستی فیش» و «لغو فاکتور»
#   - WINDOW_MIN = 15 (هم‌خوان با مهلت ۱۵ دقیقه‌ای فاکتور)
# ============================================================
import hashlib
import hmac
import html
import json
import os
import random
import re
import threading
import time
from datetime import datetime, timedelta

from telebot import types

from config import bot, SUPER_ADMIN_ID
from core import db_execute, now

BANK_SENDER = os.environ.get("BANK_SENDER", "ResalatBank")   # اسم فرستنده پیامک
BANK_ACCOUNT = os.environ.get("BANK_ACCOUNT", "")   # شماره حساب مخصوص فروش (از env؛ توی گیت‌هاب نذار)
SMS_TOKEN = os.environ.get("SMS_TOKEN", "")
PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "").rstrip("/")

WINDOW_MIN = 15            # عمر یک مبلغ یکتا (دقیقه) = مهلت واریز توی فاکتور
UNIQUE_MAX = 99            # عدد یکتا بین ۱ تا این مقدار (تومان) به مبلغ اضافه میشه
HEARTBEAT_TIMEOUT = 600    # اگه این‌قدر ثانیه پینگ نیومد => گوشی آفلاین
DUP_WINDOW_SEC = 24 * 3600  # پیامک بانک ساعت و مانده داره، پس متن عینا تکراری = ارسال دوباره
TS_FMT = "%Y-%m-%d %H:%M:%S"

_proc_lock = threading.Lock()     # پردازش پیامک‌ها پشت سر هم
_amount_lock = threading.Lock()   # تخصیص مبلغ یکتا (جلوگیری از مبلغ تکراری)
_last_ping = 0.0
_server_started = False


def to_rial(toman):
    """مبلغ تومان => ریال (چیزی که کاربر باید توی اپ بانک وارد کنه)."""
    return int(toman) * 10


# ------------------------------------------------------------
# فاکتور مشترک (همه‌ی بخش‌ها: خرید پلن، کیف پول، تمدید، افزایش حجم، نمایندگی)
# ------------------------------------------------------------
def invoice_text(payment_id, title, base_toman, pay_toman, card, holder,
                 auto=True, detail_lines=None):
    """
    متن فاکتور (یک قالب برای همه‌ی بخش‌ها). مبلغ فقط به «ریال» و بدون کاما
    (قابل کپی) نشون داده میشه.
      base_toman : مبلغ اصلی (تومان)
      pay_toman  : مبلغ یکتای قابل واریز (تومان) - فقط تو حالت auto
      auto       : True => مبلغ یکتا + تایید خودکار | False => مبلغ اصلی + فقط رسید
    """
    extra = "".join(f"{l}\n" for l in (detail_lines or []))
    off = dc_off(payment_id)
    total = base_toman
    if off:
        row = db_execute("SELECT method FROM payments WHERE id=?", (payment_id,), fetchone=True)
        if row and row["method"] == "wallet":
            total = base_toman - off       # شارژ کیف پول: مبلغ ورودی کامل است
        else:
            base_toman = total + off       # خرید: مبلغ ورودی بعد از تخفیف است
    rial = to_rial(pay_toman if auto else total)
    off_lines = (f"🎟 تخفیف: {off:,} تومان\n"
                 f"✅ <b>مبلغ کل: {total:,} تومان</b>\n") if off else ""

    if auto:
        head_title = f"⚡ <b>فاکتور {title} (تایید خودکار و آنی)</b>"
        footer = (
            f"⏱ مهلت واریز: <b>{WINDOW_MIN} دقیقه</b>\n"
            "✅ نیازی به ارسال عکس فیش نیست! به محض واریز مبلغ دقیق بالا، "
            "ظرف چند ثانیه به‌صورت خودکار تأیید می‌شود.\n"
            "📸 اگه تا چند دقیقه تأیید نشد، دکمه‌ی «ارسال دستی فیش» رو بزن "
            "و تصویر رسید رو بفرست."
        )
    else:
        head_title = f"💳 <b>فاکتور {title} (کارت‌به‌کارت)</b>"
        footer = (
            f"⏱ مهلت واریز: <b>{WINDOW_MIN} دقیقه</b>\n"
            "📸 بعد از واریز، تصویر رسید را همینجا بفرستید تا مدیریت بررسی کند."
        )

    return (
        f"{head_title}\n\n"
        f"🧾 کد فاکتور: <code>AC{payment_id}</code>\n"
        f"{extra}"
        f"🔹 مبلغ درخواستی: {base_toman:,} تومان\n"
        f"{off_lines}"
        "────────────\n"
        "💵 مبلغ دقیق قابل واریز به <b>ریال</b> (روی مبلغ بزنید کپی شود):\n"
        f"👉 <code>{rial}</code> ریال 👈\n"
        "────────────\n"
        "⚠️ <b>(حتماً عدد ریالی بالا را کپی کرده و عیناً در برنامه بانک وارد کنید)</b>\n\n"
        f"💳 شماره کارت (بزنید کپی می‌شود):\n<code>{card}</code>\n\n"
        f"👤 به نام: <b>{holder or '---'}</b>\n\n"
        f"{footer}"
    )


def invoice_kb(payment_id, auto=True):
    kb = types.InlineKeyboardMarkup()
    if auto:
        kb.add(types.InlineKeyboardButton(
            "✏️ مبلغ را اشتباه زدم / ارسال دستی فیش",
            callback_data=f"invman:{payment_id}"))
    kb.add(types.InlineKeyboardButton(
        "❌ لغو فاکتور", callback_data=f"invcancel:{payment_id}"))
    return kb


# ------------------------------------------------------------
# دیتابیس و تنظیمات
# ------------------------------------------------------------
def ensure_schema():
    try:
        db_execute("ALTER TABLE payments ADD COLUMN unique_amount INTEGER")
    except Exception:
        pass  # ستون از قبل هست
    db_execute(
        "CREATE TABLE IF NOT EXISTS sms_log (hash TEXT PRIMARY KEY, created_at TEXT)"
    )
    db_execute(
        "CREATE TABLE IF NOT EXISTS auto_settings (k TEXT PRIMARY KEY, v TEXT)"
    )


def _get_setting(key, default=None):
    row = db_execute("SELECT v FROM auto_settings WHERE k=?", (key,), fetchone=True)
    return row["v"] if row else default


def _set_setting(key, value):
    db_execute(
        "INSERT OR REPLACE INTO auto_settings (k, v) VALUES (?, ?)", (key, str(value))
    )


def is_enabled():
    """کلید روشن/خاموش ادمین (پیش‌فرض: روشن)."""
    return _get_setting("auto_enabled", "1") == "1"


def set_enabled(value):
    _set_setting("auto_enabled", "1" if value else "0")


def is_online():
    """گوشی در ۱۰ دقیقه اخیر پینگ داده؟"""
    return (time.time() - _last_ping) < HEARTBEAT_TIMEOUT


def is_auto_active():
    """ربات الان در حالت خودکار هست؟ (روشن + گوشی آنلاین)"""
    return is_enabled() and is_online()


# ------------------------------------------------------------
# زمان (با همون now() دیتابیس مقایسه می‌کنیم تا مشکل UTC/ایران نداشته باشیم)
# ------------------------------------------------------------
def _parse_dt(value):
    try:
        return datetime.strptime(value, TS_FMT)
    except Exception:
        return None


def _now_dt__auto_confirm():
    return _parse_dt(now()) or datetime.utcnow()


def _is_recent(created_at):
    dt = _parse_dt(created_at)
    if not dt:
        return False
    delta = _now_dt__auto_confirm() - dt
    return -timedelta(seconds=60) <= delta <= timedelta(minutes=WINDOW_MIN)


# ------------------------------------------------------------
# مبلغ یکتا
# ------------------------------------------------------------
def _recent_open_rows():
    rows = db_execute(
        "SELECT * FROM payments WHERE status IN ('awaiting','pending') "
        "AND unique_amount IS NOT NULL",
        fetchall=True,
    ) or []
    return [r for r in rows if _is_recent(r["created_at"])]


def assign_unique_amount(payment_id, base_toman):
    """base + عدد ۱ تا UNIQUE_MAX که با هیچ پرداخت باز دیگه‌ای برابر نباشه؛
    مبلغ رو توی همین payment ذخیره می‌کنه و برمی‌گردونه (به تومان)."""
    with _amount_lock:
        used = {r["unique_amount"] for r in _recent_open_rows() if r["id"] != payment_id}
        free = [
            base_toman + i for i in range(1, UNIQUE_MAX + 1)
            if base_toman + i not in used
        ]
        if not free:
            return None
        amount = random.choice(free)
        db_execute(
            "UPDATE payments SET unique_amount=? WHERE id=?", (amount, payment_id)
        )
        return amount


def prepare_card_payment(payment_id, base_toman):
    """توی فلوی خرید صدا بزن.
    None  => کلید ادمین (/autocard) خاموشه یا مبلغ آزاد نمونده، حالت دستی (عکس فیش)
    عدد   => مبلغ یکتا به تومان (برای نمایش به کاربر × ۱۰ = ریال)"""
    if not is_enabled():
        return None
    return assign_unique_amount(payment_id, base_toman)


def find_open_payment(amount_toman):
    rows = [r for r in _recent_open_rows() if r["unique_amount"] == amount_toman]
    return rows[0] if len(rows) == 1 else None  # دوتا بود => خودکار تایید نکن


# ------------------------------------------------------------
# پارس پیامک
# ------------------------------------------------------------
# فرمت ۱: خطِ «+95,006,640» یا «95,006,640+»
# فرمت ۲: «واریز ... 95,006,640» (فقط اگه فرمت ۱ پیدا نشد)
_DEPOSIT_RES = [
    re.compile(r"^\s*(?:\+\s*([\d,]+)|([\d,]+)\s*\+)\s*$", re.MULTILINE),
    re.compile(r"(?:واریز|deposit)\D{0,25}?([\d,]{4,})", re.IGNORECASE),
]


# ارقام فارسی/عربی و جداکننده‌های هزارگان => انگلیسی
_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٬،", "0123456789" * 2 + ",,")


def parse_deposit(msg):
    """مبلغ واریز به تومان یا None. (پیامک بانک به ریاله)"""
    msg = msg.translate(_DIGITS)
    if not BANK_ACCOUNT or BANK_SENDER not in msg or BANK_ACCOUNT not in msg:
        return None
    for rx in _DEPOSIT_RES:
        m = rx.search(msg)
        if not m:
            continue
        raw = next((g for g in m.groups() if g), None)
        digits = (raw or "").replace(",", "")
        if not digits.isdigit():
            continue
        rial = int(digits)
        if rial % 10:
            return None
        return rial // 10
    return None


def _notify_admin(text):
    try:
        bot.send_message(SUPER_ADMIN_ID, text)
    except Exception:
        pass


def process_sms(msg):
    if not is_enabled():
        return {"ok": False, "why": "disabled"}

    h = hashlib.sha256(msg.encode()).hexdigest()
    with _proc_lock:
        # ضد تکراری: فقط وقتی تکراریه که همین پیامک چند دقیقه قبل هم اومده باشه
        row = db_execute(
            "SELECT created_at FROM sms_log WHERE hash=?", (h,), fetchone=True
        )
        if row:
            dt = _parse_dt(row["created_at"])
            if dt and (_now_dt__auto_confirm() - dt).total_seconds() < DUP_WINDOW_SEC:
                return {"ok": False, "why": "duplicate"}
        db_execute(
            "INSERT OR REPLACE INTO sms_log (hash, created_at) VALUES (?, ?)",
            (h, now()),
        )

        amount = parse_deposit(msg)
        if amount is None:
            return {"ok": False, "why": "not a deposit"}

        payment = find_open_payment(amount)
        if not payment:
            _notify_admin(
                f"⚠️ واریز {amount:,} تومان ({to_rial(amount):,} ریال) رسید ولی "
                f"سفارش مطابق پیدا نشد (یا بیش از یکی بود). دستی بررسی کن."
            )
            return {"ok": False, "why": "no match"}

        pass  # همین فایل

        ok, info = approve_payment_core(payment["id"])
        if not ok:
            _notify_admin(f"⚠️ تایید خودکار #{payment['id']} ناموفق: {info}")
            return {"ok": False, "why": info}

        finish_receipt_screen(payment["user_id"])
        return {"ok": True, "payment_id": payment["id"]}


# ------------------------------------------------------------
# مانیتور heartbeat (خبر به ادمین موقع قطع/وصل شدن گوشی)
# ------------------------------------------------------------
def _monitor_loop():
    was_online = False
    while True:
        time.sleep(60)
        try:
            online = is_online()
            if is_enabled():
                if online and not was_online:
                    _notify_admin("✅ گوشی تایید خودکار آنلاین شد. حالت خودکار فعال است.")
                elif not online and was_online:
                    _notify_admin(
                        "⚠️ پینگ گوشی قطع شد. ربات موقتاً روی حالت دستی (عکس فیش) رفت "
                        "و با برگشت پینگ دوباره خودکار می‌شود."
                    )
            was_online = online
        except Exception:
            pass


# ------------------------------------------------------------
# پنل ادمین: /autocard
# ------------------------------------------------------------
def _panel_text():
    enabled = is_enabled()
    if _last_ping == 0.0:
        ping_txt = "هنوز پینگی نیامده"
    else:
        ping_txt = f"آخرین پینگ {int(time.time() - _last_ping)} ثانیه پیش"
    phone = "🟢 آنلاین" if is_online() else "🔴 آفلاین"
    mode = "⚡ فاکتور خودکار (مبلغ یکتا)" if enabled else "🧾 دستی (عکس فیش)"
    lines = [
        "🤖 تایید خودکار کارت‌به‌کارت",
        "",
        f"وضعیت: {'🟢 روشن' if enabled else '🔴 خاموش'}",
        f"گوشی: {phone} ({ping_txt})",
        f"حالت فعلی ربات: {mode}",
    ]
    if not PUBLIC_BASE_URL:
        lines += ["", "⚠️ PUBLIC_BASE_URL تنظیم نشده."]
    if not SMS_TOKEN:
        lines += ["", "⚠️ SMS_TOKEN تنظیم نشده."]
    if not BANK_ACCOUNT:
        lines += ["", "⚠️ BANK_ACCOUNT تنظیم نشده (هیچ واریزی تایید نمیشه)."]
    return "\n".join(lines)


def _panel_markup():
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton(
            "🔴 خاموش کردن" if is_enabled() else "🟢 روشن کردن",
            callback_data="autocard:toggle",
        )
    )
    kb.add(types.InlineKeyboardButton("🔄 بروزرسانی", callback_data="autocard:refresh"))
    kb.add(types.InlineKeyboardButton("📋 آدرس‌ها و JSON", callback_data="autocard:info"))
    return kb


def _info_text():
    base = PUBLIC_BASE_URL or "https://YOUR-DOMAIN"
    body = '{"sender":"{sms_number}","message":"{sms_message}"}'
    return (
        "<b>Webhook (ماکروی اول، POST)</b>\n"
        f"<code>{html.escape(base)}/sms?token={html.escape(SMS_TOKEN)}</code>\n\n"
        "<b>Heartbeat (ماکروی دوم، GET)</b>\n"
        f"<code>{html.escape(base)}/ping?token={html.escape(SMS_TOKEN)}</code>\n\n"
        "<b>Body (Content-Type: application/json)</b>\n"
        f"<code>{html.escape(body)}</code>\n\n"
        "اگر اسم متغیرهای پیامک فرق داشت، از دکمه Magic Text خود MacroDroid انتخاب کن."
    )


_handlers_registered = False


def register_admin_handlers():
    global _handlers_registered
    if _handlers_registered:
        return
    _handlers_registered = True

    @bot.message_handler(commands=["autocard"])
    def _cmd(m):
        if m.from_user.id != SUPER_ADMIN_ID:
            return
        bot.send_message(m.chat.id, _panel_text(), reply_markup=_panel_markup())

    @bot.message_handler(func=lambda m: m.text == "⚡️ تأیید خودکار" and m.from_user.id == SUPER_ADMIN_ID)
    def _button(m):
        bot.clear_step_handler_by_chat_id(m.chat.id)
        bot.send_message(m.chat.id, _panel_text(), reply_markup=_with_main(_panel_markup()))

    def _with_main(kb):
        kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="px:main"))
        return kb

    @bot.callback_query_handler(
        func=lambda c: bool(c.data) and c.data.startswith("autocard:")
    )
    def _cb(c):
        if c.from_user.id != SUPER_ADMIN_ID:
            bot.answer_callback_query(c.id)
            return
        action = c.data.split(":", 1)[1]
        if action == "info":
            bot.answer_callback_query(c.id)
            back = types.InlineKeyboardMarkup()
            back.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="autocard:panel"))
            bot.edit_message_text(_info_text(), c.message.chat.id, c.message.message_id,
                                  reply_markup=_with_main(back), parse_mode="HTML")
            return
        if action == "toggle":
            set_enabled(not is_enabled())
        try:
            bot.edit_message_text(
                _panel_text(),
                c.message.chat.id,
                c.message.message_id,
                reply_markup=_with_main(_panel_markup()),
            )
        except Exception:
            pass  # متن عوض نشده بود
        bot.answer_callback_query(c.id)

    # --------------------------------------------------------
    # دکمه‌های فاکتور: «ارسال دستی فیش» و «لغو فاکتور»
    # (برای کیف پول، تمدید، افزایش حجم و نمایندگی)
    # --------------------------------------------------------
    @bot.callback_query_handler(
        func=lambda c: bool(c.data) and c.data.startswith(("invman:", "invcancel:"))
    )
    def _inv(c):
        from core import internal_user_id

        action, pid = c.data.split(":", 1)
        pid = int(pid)
        p = db_execute("SELECT * FROM payments WHERE id=?", (pid,), fetchone=True)
        if not p or p["user_id"] != internal_user_id(c.from_user.id):
            bot.answer_callback_query(c.id, "این فاکتور پیدا نشد.", show_alert=True)
            return
        if p["status"] == "approved":
            bot.answer_callback_query(c.id, "✅ پرداختت قبلاً تأیید شده.", show_alert=True)
            return
        if p["status"] not in ("awaiting", "pending"):
            bot.answer_callback_query(c.id, "این فاکتور دیگر معتبر نیست.", show_alert=True)
            return

        chat_id, mid = c.message.chat.id, c.message.message_id

        if action == "invman":
            bot.answer_callback_query(c.id)
            text = (
                "🧾 <b>ارسال دستی فیش</b>\n\n"
                "اگه مبلغ رو اشتباه واریز کردی یا تأیید خودکار انجام نشد، "
                "<b>تصویر رسید واریز</b> رو همینجا بفرست تا مدیریت بررسی کنه.\n\n"
                f"🧾 کد فاکتور: <code>AC{pid}</code>"
            )
            try:
                bot.edit_message_text(
                    text, chat_id, mid, parse_mode="HTML",
                    reply_markup=invoice_kb(pid, auto=False),
                )
            except Exception:
                pass
            return

        # لغو فاکتور: مبلغ یکتا آزاد میشه
        if p["status"] != "awaiting":
            bot.answer_callback_query(
                c.id, "رسیدت ثبت شده و در حال بررسیه.", show_alert=True
            )
            return
        db_execute(
            "UPDATE payments SET status='expired', updated_at=? WHERE id=?",
            (now(), pid),
        )
        bot.clear_step_handler_by_chat_id(chat_id)
        bot.answer_callback_query(c.id, "فاکتور لغو شد.")
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
        try:
            bot.edit_message_text(
                "❌ <b>فاکتور لغو شد.</b>", chat_id, mid,
                parse_mode="HTML", reply_markup=kb,
            )
        except Exception:
            pass


# ------------------------------------------------------------
# FastAPI
# ------------------------------------------------------------
def start_sms_server(host="127.0.0.1", port=None):
    global _server_started
    port = port or int(os.environ.get("SMS_PORT", "8765"))
    if _server_started:
        return
    _server_started = True

    import uvicorn
    from fastapi import FastAPI, Header, HTTPException, Request
    from fastapi.concurrency import run_in_threadpool

    ensure_schema()
    app = FastAPI()

    def _auth(tok):
        if not SMS_TOKEN or not hmac.compare_digest(tok or "", SMS_TOKEN):
            raise HTTPException(403)

    @app.post("/sms")
    async def sms(req: Request, token: str = "", x_token: str = Header("")):
        _auth(token or x_token)
        raw = (await req.body())[:5000].decode("utf-8", "ignore")
        text = raw  # اگه JSON خراب بود (مثلاً خط جدید داخل پیامک)، همون متن خام
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                text = f"{data.get('sender', '')}\n{data.get('message', '')}"
        except Exception:
            pass
        return await run_in_threadpool(process_sms, text)

    @app.get("/ping")
    async def ping(token: str = "", x_token: str = Header("")):
        global _last_ping
        _auth(token or x_token)
        _last_ping = time.time()
        return {"ok": True}

    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    threading.Thread(target=uvicorn.Server(config).run, daemon=True).start()
    threading.Thread(target=_monitor_loop, daemon=True).start()


# هندلرهای /autocard و دکمه‌های فاکتور همین‌جا موقع import ثبت میشن
# (handlers_payment این فایل رو import می‌کنه) تا حتماً قبل از fallback.py
# روی bot ثبت بشن و fallback جلوشون رو نگیره.
register_admin_handlers()


# ==================== handlers_payment ====================
# ============================================================
# handlers_payment.py  [نسخه‌ی اصلاح‌شده: فاکتور ریالی مشترک در هر دو حالت]
# پرداخت کارت به کارت (مبلغ یکتا + تایید خودکار با پیامک بانک،
# و در صورت آفلاین بودن گوشی: حالت دستی با عکس رسید)،
# کیف پول، آنلاین، تأیید/رد توسط مدیر + پنل «مدیریت پرداخت‌ها»
#
# تغییر این نسخه: صفحه‌ی پرداخت خرید پلن (هم خودکار هم دستی) از
# فاکتور مشترک auto_confirm.invoice_text / invoice_kb استفاده می‌کنه؛
# یعنی مبلغ همیشه به ریال، با کد فاکتور و دکمه‌های لغو/ارسال دستی فیش.
#
# نیازمندی: pip install "qrcode[pil]" fastapi uvicorn
# ============================================================
import io
import threading
import traceback
import uuid
from html import escape as _esc

from telebot import types
from config import bot, SUPER_ADMIN_ID
from core import db_execute, get_setting, now
from core import internal_user_id, is_superadmin, get_user
from core import pasarguard_create_service
from core import create_local_service
from core import admin_only
from core import admin_keyboard, user_keyboard
from datetime import datetime
import core as cc
pass  # همین فایل

try:
    import qrcode
except ImportError:  # اگه نصب نبود، لینک فقط به‌صورت متن فرستاده میشه
    qrcode = None

PAGE_SIZE = 5  # تعداد پرداخت در هر صفحه لیست مدیریت
RECEIPT_TIMEOUT_SECONDS = 15 * 60  # مهلت ارسال رسید کارت به کارت
_TS_FMT = "%Y-%m-%d %H:%M:%S"

# chat_id -> {"token", "message_id", "timer", "plan_id", "username", "payment_id"}
_receipt_wait = {}
_wait_lock = threading.Lock()

# جلوگیری از تایید هم‌زمان یک پرداخت (دکمه‌ی ادمین + تایید خودکار)
_approve_lock = threading.Lock()


# ============================================================
# سازگاری با ماژول‌های دیگر (مثل handlers_wallet.py)
# ============================================================
def notify_admin_payment(payment):
    return


# ============================================================
# HELPERS
# ============================================================
def _now_dt__handlers_payment():
    """زمان فعلی با همون ساعتی که now() دیتابیس می‌نویسه (UTC یا ایران، فرقی نداره)."""
    try:
        return datetime.strptime(now(), _TS_FMT)
    except Exception:
        return datetime.utcnow()


def _unique_of__handlers_payment(payment):
    """مبلغ یکتای پرداخت (اگه ستونش هست و مقدار داره)، وگرنه None."""
    try:
        if "unique_amount" in payment.keys():
            return payment["unique_amount"]
    except Exception:
        pass
    return None


def _relative_time(dt_str):
    """تبدیل تاریخ ذخیره‌شده به زمان نسبی مثل '۲ ساعت پیش'."""
    try:
        dt = datetime.strptime(dt_str, _TS_FMT)
    except Exception:
        return dt_str
    diff = _now_dt__handlers_payment() - dt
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


def _user_history_stats(user_id, exclude_payment_id=None):
    """سابقه‌ی خرید کاربر: تعداد پرداخت تأییدشده + مجموع مبلغ."""
    row = db_execute(
        """
        SELECT COUNT(*) as cnt, COALESCE(SUM(amount), 0) as total
        FROM payments
        WHERE user_id=? AND status='approved'
        """,
        (user_id,),
        fetchone=True
    )
    return row["cnt"] if row else 0, row["total"] if row else 0


def _duplicate_receipt_warning(payment):
    """اگه همین عکس رسید قبلاً برای پرداخت دیگه‌ای استفاده شده باشه، هشدار می‌ده."""
    if not payment["receipt_file_id"]:
        return None
    dup = db_execute(
        """
        SELECT id FROM payments
        WHERE receipt_file_id=? AND id!=?
        LIMIT 1
        """,
        (payment["receipt_file_id"], payment["id"]),
        fetchone=True
    )
    if dup:
        return f"🚨 <b>هشدار: این رسید قبلاً برای پرداخت #{dup['id']} هم ارسال شده!</b>"
    return None


def _edit(chat_id, message_id, text, kb):
    """پیام رو ادیت می‌کنه؛ اگه نشد پیام جدید می‌فرسته. شناسه‌ی پیام نهایی رو برمی‌گردونه."""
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


def _home_kb(extra_buttons=None):
    """کیبورد شیشه‌ای با دکمه‌ی منوی اصلی (و دکمه‌های اضافه‌ی بالاش)."""
    kb = types.InlineKeyboardMarkup()
    for text, cb in (extra_buttons or []):
        kb.add(types.InlineKeyboardButton(text, callback_data=cb))
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    return kb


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


def send_service_delivery(chat_id, title, plan, config):
    """
    تحویل سرویس به کاربر: یک پیام واحد که بالاش QR کد و پایینش لینک اشتراکه.
    """
    link = config or ""
    caption = (
        f"{title}\n\n"
        "🛡 سرویس شما با موفقیت ساخته شد.\n\n"
        f"📦 پلن: {plan['name']}\n"
        f"⏳ مدت: {plan['duration']} روز\n"
        f"📊 حجم: {plan['volume']} GB\n\n"
        "🔗 لینک اشتراک:\n"
        f"<code>{_esc(link) if link else '---'}</code>"
    )
    kb = _home_kb()

    bio = _qr_bio(link)
    if bio:
        try:
            if len(caption) <= 1000:
                bot.send_photo(
                    chat_id, bio, caption=caption,
                    parse_mode="HTML", reply_markup=kb
                )
                return
            bot.send_photo(chat_id, bio, caption="📱 QR کد اشتراک")
        except Exception:
            traceback.print_exc()

    bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=kb)


# ============================================================
# مهلت ۱۵ دقیقه‌ای ارسال رسید
# ============================================================
def _cancel_receipt_wait(chat_id):
    with _wait_lock:
        wait = _receipt_wait.pop(chat_id, None)
    if wait and wait.get("timer"):
        wait["timer"].cancel()
    return wait


def _our_step_pending(chat_id):
    """
    چک می‌کنه هنوز منتظر رسید همین مرحله هستیم یا کاربر رفته جای دیگه
    (اگه نتونیم تشخیص بدیم، True برمی‌گردونه تا مهلت اعمال بشه).
    """
    try:
        handlers = bot.next_step_backend.handlers.get(chat_id) or []
    except Exception:
        return True
    for h in handlers:
        cb = getattr(h, "callback", None)
        if cb is None and isinstance(h, dict):
            cb = h.get("callback")
        if cb is None:
            return True
        if cb is receive_plan_receipt:
            return True
    return False


def _expire_receipt_wait(chat_id, token):
    with _wait_lock:
        wait = _receipt_wait.get(chat_id)
        if not wait or wait["token"] != token:
            return
        _receipt_wait.pop(chat_id, None)

    # کاربر مرحله رو ترک کرده؛ به صفحه‌ی فعلیش دست نمی‌زنیم
    if not _our_step_pending(chat_id):
        return

    bot.clear_step_handler_by_chat_id(chat_id)

    # فاکتور منقضی بشه تا مبلغ یکتاش آزاد بشه و واریز دیرهنگام اشتباهی تأیید نشه
    if wait.get("payment_id"):
        try:
            db_execute(
                "UPDATE payments SET status='expired', updated_at=? "
                "WHERE id=? AND status='awaiting'",
                (now(), wait["payment_id"])
            )
        except Exception:
            traceback.print_exc()

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔄 شروع دوباره", callback_data="buy_back_home"))
    kb.add(types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="go_home"))
    text = (
        "⏰ <b>مهلت پرداخت تموم شد</b>\n\n"
        "برای ادامه‌ی خرید باید مراحل رو از اول شروع کنی."
    )
    try:
        bot.edit_message_text(
            text, chat_id, wait["message_id"],
            reply_markup=kb, parse_mode="HTML"
        )
    except Exception:
        try:
            bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
        except Exception:
            traceback.print_exc()


def finish_receipt_screen(internal_uid):
    """بعد از تأیید پرداخت: انتظار رسید لغو و صفحه‌ی کارت‌به‌کارت کاربر بسته میشه."""
    user = db_execute("SELECT * FROM users WHERE id=?", (internal_uid,), fetchone=True)
    if not user:
        return
    chat_id = user["telegram_id"]
    wait = _cancel_receipt_wait(chat_id)
    bot.clear_step_handler_by_chat_id(chat_id)
    if wait and wait.get("message_id"):
        try:
            bot.edit_message_text(
                "✅ <b>پرداخت دریافت شد.</b>", chat_id, wait["message_id"],
                parse_mode="HTML", reply_markup=_home_kb()
            )
        except Exception:
            pass


# ============================================================
# MANUAL PAYMENT (plan purchase) - card to card
# حالت خودکار: مبلغ یکتا (نمایش به ریال) + تایید با پیامک
# حالت دستی (گوشی آفلاین یا تایید خودکار خاموش): فقط عکس رسید
# هر دو حالت از فاکتور مشترک ریالی استفاده می‌کنن.
# ============================================================
def _receipt_screen_text(plan, pay_amount, auto=False, error=None, payment_id=None):
    """
    pay_amount همیشه به «تومان» هست و تو فاکتور به ریال (×۱۰) نشون داده میشه،
    چون پیامک بانک به ریاله و کاربر باید همین عدد رو توی اپ بانک وارد کنه.
    """
    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")
    text = ""
    if error:
        text += f"{error}\n\n"
    text += invoice_text(
        payment_id or 0, "خرید سرویس", plan["price"], pay_amount,
        card, holder, auto,
        detail_lines=[f"📦 پلن: {plan['name']}"],
    )
    return text


def _receipt_cancel_kb(payment_id=None, auto=True):
    """
    با payment_id: دکمه‌های فاکتور (ارسال دستی فیش + لغو فاکتور).
    بدون payment_id: فقط دکمه‌ی بازگشت (صفحه‌ی قدیمیِ ارسال دستی).
    """
    if payment_id:
        return invoice_kb(payment_id, auto)
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="paycancel"))
    return kb


@bot.callback_query_handler(func=lambda call: call.data.startswith("manual:"))
@with_discount
def manual_payment(call):
    parts = call.data.split(":", 2)
    plan_id = int(parts[1])
    username = parts[2] if len(parts) > 2 else None

    plan = db_execute(
        "SELECT * FROM plans WHERE id=? AND active=1",
        (plan_id,),
        fetchone=True
    )
    if not plan:
        bot.answer_callback_query(call.id, "پلن پیدا نشد", show_alert=True)
        return
    plan = dict(plan)
    plan["price"] = dc_price(call, plan["price"])
    card = get_setting("card_number", "")
    if not card:
        bot.answer_callback_query(
            call.id,
            "پرداخت کارت به کارت فعلاً تنظیم نشده.",
            show_alert=True
        )
        return

    chat_id = call.message.chat.id
    bot.answer_callback_query(call.id)

    # هر انتظار قبلی (اگه بود) لغو بشه
    _cancel_receipt_wait(chat_id)
    bot.clear_step_handler_by_chat_id(chat_id)

    # پرداخت‌های در انتظارِ قبلیِ همین کاربر منقضی بشن (مبلغ یکتاشون آزاد میشه)
    user_id = internal_user_id(call.from_user.id)
    db_execute(
        "UPDATE payments SET status='expired', updated_at=? "
        "WHERE user_id=? AND status='awaiting'",
        (now(), user_id)
    )
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method,
     custom_username, status, created_at, updated_at)
    VALUES (?, ?, ?, 'manual', ?, 'awaiting', ?, ?)
    """, (
        user_id, plan_id, plan["price"], username, now(), now()
    ))
    payment_id = db_execute(
        "SELECT id FROM payments WHERE user_id=? AND status='awaiting' "
        "ORDER BY id DESC LIMIT 1",
        (user_id,), fetchone=True
    )["id"]
    dc_link(call, payment_id)

    # مبلغ یکتا (به تومان) فقط وقتی که تایید خودکار روشنه و گوشی آنلاینه؛
    # در غیر این صورت (یا اگه مبلغ آزاد پیدا نشد) None => حالت دستی با عکس رسید
    pay_amount = prepare_card_payment(payment_id, plan["price"])
    auto = pay_amount is not None
    if not auto:
        pay_amount = plan["price"]

    # همون پیام روش پرداخت به صفحه‌ی کارت به کارت (فاکتور ریالی) تبدیل میشه
    message_id = _edit(
        chat_id, call.message.message_id,
        _receipt_screen_text(plan, pay_amount, auto=auto, payment_id=payment_id),
        _receipt_cancel_kb(payment_id, auto)
    )

    token = uuid.uuid4().hex
    timer = threading.Timer(
        RECEIPT_TIMEOUT_SECONDS, _expire_receipt_wait, args=(chat_id, token)
    )
    timer.daemon = True
    with _wait_lock:
        _receipt_wait[chat_id] = {
            "token": token,
            "message_id": message_id,
            "timer": timer,
            "plan_id": plan_id,
            "username": username,
            "payment_id": payment_id,
        }
    timer.start()

    bot.register_next_step_handler_by_chat_id(
        chat_id, receive_plan_receipt, plan_id, username, payment_id
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("paymanual:"))
def payment_switch_to_manual(call):
    """(نسخه‌ی قدیمی دکمه) کاربر مبلغ رو اشتباه زده: صفحه‌ی ارسال عکس فیش."""
    chat_id = call.message.chat.id
    try:
        payment_id = int(call.data.split(":")[1])
    except Exception:
        bot.answer_callback_query(call.id)
        return

    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment:
        bot.answer_callback_query(call.id, "سفارش پیدا نشد.", show_alert=True)
        return
    if payment["status"] == "approved":
        bot.answer_callback_query(call.id, "✅ پرداختت قبلاً تأیید شده.", show_alert=True)
        return
    if payment["status"] not in ("awaiting", "pending"):
        bot.answer_callback_query(call.id, "این سفارش دیگر معتبر نیست.", show_alert=True)
        return

    plan = db_execute("SELECT * FROM plans WHERE id=?", (payment["plan_id"],), fetchone=True)
    if not plan:
        bot.answer_callback_query(call.id, "پلن پیدا نشد.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    text = (
        "🧾 <b>ارسال دستی فیش</b>\n\n"
        "اگه مبلغ رو اشتباه واریز کردی یا تأیید خودکار انجام نشد، "
        "<b>تصویر رسید واریز</b> رو همینجا بفرست تا مدیریت بررسی کنه.\n\n"
        f"🧾 کد فاکتور: <code>AC{payment_id}</code>\n"
        f"💰 مبلغ پلن: {plan['price']:,} تومان\n"
        "⏰ مهلت: <b>۱۵ دقیقه</b>"
    )
    _edit(chat_id, call.message.message_id, text, _receipt_cancel_kb(payment_id, False))

    # اگه به هر دلیلی انتظار رسید فعال نبود، دوباره فعالش کن
    wait = _receipt_wait.get(chat_id)
    if not wait or wait.get("payment_id") != payment_id:
        token = uuid.uuid4().hex
        timer = threading.Timer(
            RECEIPT_TIMEOUT_SECONDS, _expire_receipt_wait, args=(chat_id, token)
        )
        timer.daemon = True
        old = _cancel_receipt_wait(chat_id)
        with _wait_lock:
            _receipt_wait[chat_id] = {
                "token": token,
                "message_id": call.message.message_id,
                "timer": timer,
                "plan_id": payment["plan_id"],
                "username": payment["custom_username"] if "custom_username" in payment.keys() else None,
                "payment_id": payment_id,
            }
        timer.start()
        bot.register_next_step_handler_by_chat_id(
            chat_id, receive_plan_receipt,
            payment["plan_id"],
            payment["custom_username"] if "custom_username" in payment.keys() else None,
            payment_id
        )


@bot.callback_query_handler(func=lambda call: call.data == "paycancel")
def payment_cancel(call):
    """بازگشت از صفحه‌ی ارسال رسید به انتخاب روش پرداخت."""
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    wait = _cancel_receipt_wait(chat_id)
    bot.clear_step_handler_by_chat_id(chat_id)

    # مبلغ یکتای این صفحه آزاد بشه
    if wait and wait.get("payment_id"):
        db_execute(
            "UPDATE payments SET status='expired', updated_at=? "
            "WHERE id=? AND status='awaiting'",
            (now(), wait["payment_id"])
        )

    from user import show_payment_methods, show_panels

    plan = None
    if wait and wait.get("plan_id"):
        plan = db_execute(
            "SELECT * FROM plans WHERE id=? AND active=1",
            (wait["plan_id"],), fetchone=True
        )
    if plan and wait.get("username"):
        show_payment_methods(
            chat_id, call.from_user.id, plan, wait["username"],
            call.message.message_id
        )
    else:
        show_panels(chat_id, call.message.message_id)


def receive_plan_receipt(message, plan_id, username, payment_id):
    chat_id = message.chat.id
    cc.drop(message)  # عکس/پیام کاربر از چت پاک بشه (file_id معتبر می‌مونه)

    wait = _receipt_wait.get(chat_id)
    screen_id = wait["message_id"] if wait else cc.get_screen(chat_id)

    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    plan = db_execute("SELECT * FROM plans WHERE id=?", (plan_id,), fetchone=True)
    if not payment or not plan:
        _cancel_receipt_wait(chat_id)
        _edit(chat_id, screen_id, "❌ این سفارش دیگر معتبر نیست.", _home_kb())
        return

    if payment["status"] == "approved":
        _cancel_receipt_wait(chat_id)
        _edit(chat_id, screen_id, "✅ پرداختت قبلاً تأیید شده.", _home_kb())
        return

    if payment["status"] == "expired":
        _cancel_receipt_wait(chat_id)
        _edit(
            chat_id, screen_id,
            "❌ این فاکتور لغو یا منقضی شده. دوباره خرید رو شروع کن.",
            _home_kb([("🔄 خرید دوباره", "buy_back_home")])
        )
        return

    if not message.photo:
        unique = _unique_of__handlers_payment(payment)
        _edit(
            chat_id, screen_id,
            _receipt_screen_text(
                plan, unique or payment["amount"], auto=bool(unique),
                error="❌ <b>لطفاً تصویر رسید را ارسال کن.</b>",
                payment_id=payment_id
            ),
            _receipt_cancel_kb(payment_id, bool(unique))
        )
        bot.register_next_step_handler_by_chat_id(
            chat_id, receive_plan_receipt, plan_id, username, payment_id
        )
        return

    # رسید رسید؛ تایمر لغو بشه
    _cancel_receipt_wait(chat_id)

    db_execute(
        "UPDATE payments SET receipt_file_id=?, receipt_type='photo', "
        "status='pending', updated_at=? WHERE id=? AND status='awaiting'",
        (message.photo[-1].file_id, now(), payment_id)
    )

    # اگه همین لحظه خودکار تأیید شد یا سفارش منقضی شده بود، پیام اشتباه نشون ندیم
    fresh = db_execute(
        "SELECT status FROM payments WHERE id=?", (payment_id,), fetchone=True
    )
    if not fresh or fresh["status"] != "pending":
        if fresh and fresh["status"] == "approved":
            return  # صفحه‌ی «پرداخت دریافت شد» قبلاً نمایش داده شده
        _edit(chat_id, screen_id, "❌ این سفارش دیگر معتبر نیست.", _home_kb())
        return

    _edit(
        chat_id, screen_id,
        "✅ <b>رسید شما ثبت شد.</b>\n\n"
        "⏳ اگه واریز با مبلغ دقیق انجام شده باشه خودکار تأیید میشه، "
        "وگرنه مدیریت بررسی می‌کنه.",
        _home_kb()
    )


# ============================================================
# WALLET PAYMENT (plan purchase) - pay with balance
# ============================================================
@bot.callback_query_handler(func=lambda call: call.data.startswith("walletpay:"))
@with_discount
def wallet_payment(call):
    parts = call.data.split(":", 2)
    plan_id = int(parts[1])
    username = parts[2] if len(parts) > 2 else None

    plan = db_execute(
        "SELECT * FROM plans WHERE id=? AND active=1",
        (plan_id,),
        fetchone=True
    )
    if not plan:
        bot.answer_callback_query(call.id, "پلن پیدا نشد", show_alert=True)
        return
    plan = dict(plan)
    plan["price"] = dc_price(call, plan["price"])

    user = get_user(call.from_user.id)
    if not user:
        bot.answer_callback_query(call.id, "کاربر پیدا نشد.", show_alert=True)
        return

    if user["balance"] < plan["price"]:
        bot.answer_callback_query(
            call.id,
            f"❌ موجودی کیف پول کافی نیست.\n"
            f"موجودی: {user['balance']:,} | قیمت: {plan['price']:,}",
            show_alert=True
        )
        return

    panel = db_execute(
        "SELECT * FROM panels WHERE id=? AND active=1",
        (plan["panel_id"],),
        fetchone=True
    )
    if not panel:
        bot.answer_callback_query(call.id, "پنل این پلن فعال نیست.", show_alert=True)
        return

    bot.answer_callback_query(call.id, "⏳ در حال ساخت سرویس...")

    result = pasarguard_create_service(
        panel=panel,
        telegram_user=user,
        plan=plan,
        desired_username=username
    )

    if not result["success"]:
        cc.show(
            call.message.chat.id,
            "❌ ساخت سرویس ناموفق بود. لطفاً بعداً دوباره تلاش کنید یا با پشتیبانی تماس بگیرید.\n\n"
            f"<code>{result['error']}</code>",
            key="err",
            parse_mode="HTML"
        )
        bot.send_message(
            SUPER_ADMIN_ID,
            "⚠️ پرداخت کیف‌پولی ناموفق بود چون ساخت سرویس PasarGuard خطا داد.\n\n"
            f"User: {user['telegram_id']}\n"
            f"خطا: {result['error']}"
        )
        return

    # کسر از کیف پول
    db_execute("UPDATE users SET balance=balance-? WHERE id=?", (plan["price"], user["id"]))
    db_execute("""
    INSERT INTO transactions
    (user_id, amount, type, description, reference, created_at)
    VALUES (?, ?, 'debit', ?, ?, ?)
    """, (
        user["id"], -plan["price"], f"خرید پلن {plan['name']} (کیف پول)",
        f"plan:{plan_id}", now()
    ))

    service = create_local_service(user=user, plan=plan, panel=panel, result=result)

    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method,
     custom_username, service_id,
     status, created_at, updated_at)
    VALUES (?, ?, ?, 'wallet_purchase', ?, ?, 'approved', ?, ?)
    """, (
        user["id"], plan_id, plan["price"], username, service["id"], now(), now()
    ))
    dc_link(call)

    cc.drop_screen(call.message.chat.id)
    cc.safe_delete(call.message.chat.id, call.message.message_id)
    send_service_delivery(
        call.message.chat.id,
        "🎉 <b>پرداخت با موفقیت انجام شد!</b>",
        plan,
        service["config"]
    )


# ============================================================
# PAYMENT MANAGEMENT PANEL (فیلتر تب‌دار + صفحه‌بندی + آمار)
# ============================================================
STATUS_TABS = [
    ("pending", "🟡 در انتظار"),
    ("approved", "✅ تأییدشده"),
    ("rejected", "❌ ردشده"),
    ("all", "📋 همه"),
]


def _payment_row_label(payment):
    status_icon = {
        "pending": "🟡", "approved": "✅", "rejected": "❌",
        "awaiting": "⏳", "expired": "⌛"
    }.get(payment["status"], "▫️")
    user = db_execute("SELECT * FROM users WHERE id=?", (payment["user_id"],), fetchone=True)
    uname = f"@{user['username']}" if user and user["username"] else (user["telegram_id"] if user else "?")
    when = _relative_time(payment["created_at"])
    return f"{status_icon} #{payment['id']} | {payment['amount']:,} | {uname} | {when}"


def _today_summary():
    # «امروز» با همون ساعتی که now() می‌نویسه مقایسه میشه (نه date('now') اس‌کیوئل‌ایت)
    row = db_execute(
        """
        SELECT COALESCE(SUM(amount),0) as total, COUNT(*) as cnt
        FROM payments
        WHERE status='approved' AND substr(updated_at,1,10)=substr(?,1,10)
        """,
        (now(),),
        fetchone=True
    )
    pending_cnt = db_execute(
        "SELECT COUNT(*) as c FROM payments WHERE status='pending'",
        fetchone=True
    )["c"]
    return row["total"] if row else 0, row["cnt"] if row else 0, pending_cnt


def _build_payment_list_keyboard(status, page):
    where = "" if status == "all" else "WHERE status=?"
    params = () if status == "all" else (status,)

    total = db_execute(
        f"SELECT COUNT(*) as c FROM payments {where}",
        params,
        fetchone=True
    )["c"]

    offset = page * PAGE_SIZE
    rows = db_execute(
        f"""
        SELECT * FROM payments
        {where}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
        """,
        params + (PAGE_SIZE, offset),
        fetchall=True
    ) or []

    kb = types.InlineKeyboardMarkup()

    tab_buttons = []
    for tab_key, tab_label in STATUS_TABS:
        label = f"• {tab_label} •" if tab_key == status else tab_label
        tab_buttons.append(types.InlineKeyboardButton(label, callback_data=f"paymgmt:{tab_key}:0"))
    kb.row(*tab_buttons[:2])
    kb.row(*tab_buttons[2:])

    for p in rows:
        kb.add(types.InlineKeyboardButton(_payment_row_label(p), callback_data=f"paydetail:{p['id']}:{status}:{page}"))

    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ قبلی", callback_data=f"paymgmt:{status}:{page-1}"))
    if offset + PAGE_SIZE < total:
        nav.append(types.InlineKeyboardButton("بعدی ➡️", callback_data=f"paymgmt:{status}:{page+1}"))
    if nav:
        kb.row(*nav)

    kb.add(types.InlineKeyboardButton("🔄 بروزرسانی", callback_data=f"paymgmt:{status}:{page}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="paymgmt_back"))

    return kb, total, rows


def _render_payment_panel_text(status, page):
    kb, total, rows = _build_payment_list_keyboard(status, page)

    today_total, today_cnt, pending_cnt = _today_summary()
    status_label = dict(STATUS_TABS).get(status, status)

    header = (
        "💳 <b>مدیریت پرداخت‌ها</b>\n\n"
        f"📊 امروز: <b>{today_total:,}</b> تومان ({today_cnt} تراکنش تأییدشده)\n"
        f"🟡 در انتظار بررسی: <b>{pending_cnt}</b>\n"
        "━━━━━━━━━━━━━\n"
    )

    if total == 0:
        text = header + f"چیزی توی «{status_label}» نیست."
    else:
        text = header + f"نمایش «{status_label}» — {total} مورد، صفحه {page+1}"

    return text, kb


@bot.message_handler(func=lambda m: m.text == "💰 پرداخت‌ها")
@admin_only
def open_payment_management(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    cc.drop(message)
    text, kb = _render_payment_panel_text("pending", 0)
    cc.show(message.chat.id, text, key="admin_menu", reply_markup=kb, parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data == "paymgmt_back")
def payment_management_back(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "دسترسی ندارید", show_alert=True)
        return
    if not cc.is_screen(call.message.chat.id, call.message.message_id, "admin_menu"):
        try:
            bot.edit_message_reply_markup(call.message.chat.id, call.message.message_id, reply_markup=None)
        except Exception:
            pass
    cc.show(
        call.message.chat.id,
        "🏠 بازگشت به منوی اصلی",
        key="admin_menu",
        reply_markup=admin_keyboard()
    )
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("paymgmt:"))
def payment_management_panel(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "دسترسی ندارید", show_alert=True)
        return

    _, status, page = call.data.split(":")
    page = int(page)
    text, kb = _render_payment_panel_text(status, page)

    cc.drop_screen(call.message.chat.id, "admin_receipt")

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
            cc.safe_delete(call.message.chat.id, call.message.message_id)
            cc.show(call.message.chat.id, text, key="admin_menu", reply_markup=kb, parse_mode="HTML")

    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("paydetail:"))
def payment_detail(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "دسترسی ندارید", show_alert=True)
        return

    _, payment_id, status, page = call.data.split(":")
    payment_id = int(payment_id)

    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment:
        bot.answer_callback_query(call.id, "پرداخت پیدا نشد.", show_alert=True)
        return

    user = db_execute("SELECT * FROM users WHERE id=?", (payment["user_id"],), fetchone=True)
    plan = None
    if payment["plan_id"]:
        plan = db_execute("SELECT * FROM plans WHERE id=?", (payment["plan_id"],), fetchone=True)

    username = f"@{user['username']}" if user and user["username"] else "بدون یوزرنیم"
    custom_username = payment["custom_username"] if "custom_username" in payment.keys() else None

    hist_cnt, hist_total = _user_history_stats(payment["user_id"])
    trust_line = (
        f"⭐️ سابقه: {hist_cnt} خرید تأییدشده قبلی | مجموع {hist_total:,} تومان"
        if hist_cnt > 0 else "🆕 اولین خرید این کاربر"
    )

    dup_warning = _duplicate_receipt_warning(payment)

    payment_type = payment["type"] if "type" in payment.keys() else "purchase"
    type_label_map = {
        "purchase": "🛒 خرید سرویس جدید",
        "renew": "🔄 تمدید سرویس",
        "increase": "📈 افزایش حجم",
        "wallet": "💰 شارژ کیف پول",
        "reseller": "🤝 شارژ استخر نمایندگی",
    }
    type_label = type_label_map.get(payment_type, payment_type)

    extra_line = ""
    if payment_type == "renew":
        extra_line = f"⏳ روزهای اضافه‌شونده: {payment['extra_days']}\n"
    elif payment_type == "increase":
        extra_line = f"➕ حجم اضافه‌شونده: {payment['extra_volume']} GB\n"

    reseller_plan = None
    if payment_type == "reseller":
        rp_id = payment["reseller_plan_id"] if "reseller_plan_id" in payment.keys() else None
        if rp_id:
            reseller_plan = db_execute("SELECT * FROM reseller_plans WHERE id=?", (rp_id,), fetchone=True)

    if reseller_plan:
        plan_line = f"📦 پلن نمایندگی: {reseller_plan['name']} ({reseller_plan['volume_gb']} GB)\n"
    else:
        plan_line = f"📦 پلن: {plan['name'] if plan else '---'}\n"

    unique_line = ""
    if _unique_of__handlers_payment(payment):
        u = payment["unique_amount"]
        unique_line = f"🎯 مبلغ یکتای واریزی: {u:,} تومان ({to_rial(u):,} ریال)\n"

    text = (
        "💳 <b>جزئیات پرداخت</b>\n\n"
        f"🆔 Payment: <code>{payment['id']}</code>\n"
        f"🏷 نوع: {type_label}\n"
        f"👤 کاربر: {username}\n"
        f"🆔 Telegram ID: <code>{user['telegram_id'] if user else '---'}</code>\n"
        f"💰 مبلغ: {payment['amount']:,} تومان\n"
        + (f"🎟 تخفیف {dc_off(payment['id']):,} | واریزی باید: "
           f"{payment['amount'] - dc_off(payment['id']):,} تومان\n" if payment["method"] == "wallet" and dc_off(payment['id']) else "") +
        f"{unique_line}"
        f"{plan_line}"
        f"{extra_line}"
        f"🏷 نام سرویس: {custom_username or '---'}\n"
        f"📌 روش: {payment['method']}\n"
        f"📍 وضعیت: {payment['status']}\n"
        f"🕒 {_relative_time(payment['created_at'])}\n\n"
        f"{trust_line}"
    )
    if dup_warning:
        text = dup_warning + "\n\n" + text

    kb = types.InlineKeyboardMarkup()
    if payment["status"] == "pending":
        kb.row(
            types.InlineKeyboardButton("✅  تأیید", callback_data=f"payapprove:{payment['id']}:{status}:{page}"),
            types.InlineKeyboardButton("❌  رد", callback_data=f"payreject:{payment['id']}:{status}:{page}")
        )
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت به لیست", callback_data=f"paymgmt:{status}:{page}"))

    cc.drop_screen(call.message.chat.id, "admin_receipt")
    if payment["receipt_file_id"]:
        try:
            photo_msg = bot.send_photo(call.message.chat.id, payment["receipt_file_id"], caption="🧾 رسید پرداخت")
            cc.track(call.message.chat.id, photo_msg.message_id, "admin_receipt")
        except Exception:
            pass

    try:
        bot.edit_message_text(
            text,
            call.message.chat.id,
            call.message.message_id,
            reply_markup=kb,
            parse_mode="HTML"
        )
    except Exception:
        bot.send_message(call.message.chat.id, text, reply_markup=kb, parse_mode="HTML")

    bot.answer_callback_query(call.id)


# ============================================================
# APPROVE  (هسته‌ی مشترک: دکمه‌ی ادمین + تایید خودکار با پیامک)
# ============================================================
def approve_payment_core(payment_id):
    """
    پرداخت رو تأیید و اعمال می‌کنه. خروجی: (ok, info)
    فقط برای پرداخت‌های pending یا awaiting کار می‌کنه و با قفل از
    تایید دوباره جلوگیری می‌کنه.
    """
    with _approve_lock:
        payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
        if not payment or payment["status"] not in ("pending", "awaiting"):
            return False, "این پرداخت قبلاً بررسی شده."

        payment_type = payment["type"] if "type" in payment.keys() else "purchase"

        # تمدید سرویس / افزایش حجم
        if payment_type in ("renew", "increase"):
            from user import apply_manual_renew_or_increase
            ok, info = apply_manual_renew_or_increase(payment)
            if not ok:
                return False, info
            db_execute("UPDATE payments SET status='approved', updated_at=? WHERE id=?", (now(), payment_id))
            return True, "ok"

        # شارژ استخر حجم نمایندگی
        if payment_type == "reseller":
            from reseller import apply_reseller_topup
            ok, info = apply_reseller_topup(payment)
            if not ok:
                return False, info
            db_execute("UPDATE payments SET status='approved', updated_at=? WHERE id=?", (now(), payment_id))
            return True, "ok"

        user = db_execute("SELECT * FROM users WHERE id=?", (payment["user_id"],), fetchone=True)

        # شارژ کیف پول (فقط مبلغ پایه، نه مبلغ یکتا)
        if payment["method"] == "wallet":
            db_execute("UPDATE users SET balance=balance+? WHERE id=?", (payment["amount"], payment["user_id"]))
            db_execute("""
            INSERT INTO transactions
            (user_id, amount, type, description, reference, created_at)
            VALUES (?, ?, 'credit', ?, ?, ?)
            """, (
                payment["user_id"], payment["amount"], "شارژ کیف پول",
                f"payment:{payment_id}", now()
            ))
            db_execute("UPDATE payments SET status='approved', updated_at=? WHERE id=?", (now(), payment_id))
            if user:
                bot.send_message(
                    user["telegram_id"],
                    f"✅  پرداخت تأیید شد.\n\n"
                    f"💰 مبلغ <b>{payment['amount']:,}</b> تومان "
                    f"به کیف پول شما اضافه شد.",
                    parse_mode="HTML",
                    reply_markup=_home_kb()
                )
            return True, "ok"

        # سرویس VPN
        plan = db_execute("SELECT * FROM plans WHERE id=?", (payment["plan_id"],), fetchone=True)
        if not plan or not user:
            return False, "اطلاعات پرداخت ناقص است."
        panel = None
        if plan["panel_id"]:
            panel = db_execute("SELECT * FROM panels WHERE id=? AND active=1", (plan["panel_id"],), fetchone=True)
        if not panel:
            panel = db_execute("""
            SELECT * FROM panels
            WHERE active=1
            ORDER BY assigned_sales ASC, id ASC
            LIMIT 1
            """, fetchone=True)
        if not panel:
            return False, "هیچ پنل فعالی برای ساخت سرویس وجود ندارد."

        custom_username = payment["custom_username"] if "custom_username" in payment.keys() else None

        result = pasarguard_create_service(
            panel=panel,
            telegram_user=user,
            plan=plan,
            desired_username=custom_username
        )
        if not result["success"]:
            return False, f"ساخت سرویس PasarGuard ناموفق بود: {result['error']}"

        service = create_local_service(user=user, plan=plan, panel=panel, result=result)
        db_execute("""
        UPDATE payments
        SET status='approved', service_id=?, updated_at=?
        WHERE id=?
        """, (service["id"], now(), payment_id))

        send_service_delivery(
            user["telegram_id"],
            "🎉 <b>پرداخت شما تأیید شد!</b>",
            plan,
            service["config"]
        )
        return True, "ok"


@bot.callback_query_handler(func=lambda call: call.data.startswith("payapprove:"))
def approve_payment(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "دسترسی ندارید", show_alert=True)
        return

    parts = call.data.split(":")
    payment_id = int(parts[1])
    status = parts[2] if len(parts) > 2 else "pending"
    page = parts[3] if len(parts) > 3 else "0"

    ok, info = approve_payment_core(payment_id)
    if not ok:
        bot.answer_callback_query(call.id, f"خطا: {info}", show_alert=True)
        if "ساخت سرویس" in str(info):
            bot.send_message(
                SUPER_ADMIN_ID,
                "⚠️ پرداخت تأیید نشد چون ساخت سرویس موفق نبود.\n\n"
                f"Payment: {payment_id}\nخطا: {info}"
            )
        return

    row = db_execute("SELECT user_id FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if row:
        finish_receipt_screen(row["user_id"])
    bot.answer_callback_query(call.id, "✅ تأیید شد.")
    payment_management_panel(_fake_call(call, f"paymgmt:{status}:{page}"))


# ============================================================
# REJECT
# ============================================================
def _reject_buttons(payment):
    """دکمه‌های پیام ردشدن بر اساس نوع پرداخت."""
    payment_type = payment["type"] if "type" in payment.keys() else "purchase"
    if payment["method"] == "wallet" or payment_type == "wallet":
        return []
    if payment_type in ("renew", "increase"):
        return [("🔐 سرویس‌های من", "services_back")]
    if payment_type == "reseller":
        return [("💼 پنل نمایندگی", "res_menu")]
    return [("🔄 خرید دوباره", "buy_back_home")]


@bot.callback_query_handler(func=lambda call: call.data.startswith("payreject:"))
def reject_payment(call):
    if not is_superadmin(call.from_user.id):
        return

    parts = call.data.split(":")
    payment_id = int(parts[1])
    status = parts[2] if len(parts) > 2 else "pending"
    page = parts[3] if len(parts) > 3 else "0"

    with _approve_lock:
        payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
        if not payment or payment["status"] != "pending":
            bot.answer_callback_query(call.id, "این پرداخت قبلاً بررسی شده.", show_alert=True)
            return
        db_execute("UPDATE payments SET status='rejected', updated_at=? WHERE id=?", (now(), payment_id))

    user = db_execute("SELECT * FROM users WHERE id=?", (payment["user_id"],), fetchone=True)
    if user:
        bot.send_message(
            user["telegram_id"],
            "❌ <b>رسید پرداخت شما رد شد.</b>\n\n"
            "در صورت اشتباه، دوباره اقدام کنید.",
            parse_mode="HTML",
            reply_markup=_home_kb(_reject_buttons(payment))
        )
    bot.answer_callback_query(call.id, "پرداخت رد شد ❌ ")
    payment_management_panel(_fake_call(call, f"paymgmt:{status}:{page}"))


def _fake_call(call, new_data):
    """برای بازگشت به لیست بعد از تأیید/رد، یک آبجکت call با data جدید می‌سازیم."""
    call.data = new_data
    return call


# ============================================================
# ONLINE PAYMENT (stub)
# ============================================================
@bot.callback_query_handler(func=lambda call: call.data.startswith("online:"))
def online_payment(call):
    provider = get_setting("gateway_provider", "")
    if not provider:
        bot.answer_callback_query(call.id, "درگاه پرداخت تنظیم نشده.", show_alert=True)
        return
    cc.show(
        call.message.chat.id,
        "🌐 درگاه آنلاین فعال است، اما اتصال نهایی "
        "به API درگاه انتخابی نیاز به مشخصات همان درگاه دارد.",
        key="err"
    )


# ==================== handlers_wallet ====================
# ============================================================
# handlers_wallet.py  [نسخه‌ی کامل با فاکتور ریالی + تایید خودکار شارژ]
# کیف پول: نمایش موجودی، شارژ (فاکتور ریالی + تایید خودکار با پیامک،
# و در صورت آفلاین بودن گوشی: حالت دستی با عکس رسید)، تاریخچه تراکنش
# ============================================================

from telebot import types

from config import bot
from core import db_execute, get_setting, now
from core import get_user, internal_user_id
pass  # همین فایل
from core import user_keyboard
pass  # همین فایل
import core as cc


def _unique_of__handlers_wallet(payment):
    """مبلغ یکتای پرداخت (اگه ستونش هست و مقدار داره)، وگرنه None."""
    try:
        if "unique_amount" in payment.keys():
            return payment["unique_amount"]
    except Exception:
        pass
    return None


@bot.message_handler(func=lambda m: m.text == "👛 کیف پول")
def wallet(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    cc.drop(message)
    render_wallet_menu(message.chat.id, message.from_user.id)


def render_wallet_menu(chat_id, from_user_id, message_id=None):
    user = get_user(from_user_id)
    balance = user["balance"] if user else 0

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💳 شارژ کیف پول", callback_data="wallet_topup"))
    kb.add(types.InlineKeyboardButton("📜 تاریخچه تراکنش", callback_data="wallet_history"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="wallet:back_main"))

    text = (
        f"💰 <b>کیف پول</b>\n\n"
        f"موجودی: <b>{balance:,} تومان</b>\n\n"
        "👇 از دکمه‌های زیر همین پیام استفاده کن:"
    )

    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass
    cc.show(chat_id, text, reply_markup=kb, parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data == "wallet:menu")
def wallet_menu_cb(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    render_wallet_menu(call.message.chat.id, call.from_user.id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data == "wallet:back_main")
def wallet_back_main(call):
    bot.answer_callback_query(call.id)
    cc.show(call.message.chat.id, "🏠 بازگشت به منوی اصلی", reply_markup=user_keyboard())


@bot.callback_query_handler(func=lambda call: call.data == "wallet_topup")
def wallet_topup(call):
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 انصراف و بازگشت", callback_data="wallet:menu"))

    try:
        bot.edit_message_text(
            "💳 با استفاده از کیبورد گوشیت، مبلغ شارژ رو به تومان تایپ کن و بفرست 👇",
            chat_id, call.message.message_id, reply_markup=kb
        )
    except Exception:
        cc.show(chat_id, "💳 با استفاده از کیبورد گوشیت، مبلغ شارژ رو به تومان تایپ کن و بفرست 👇", reply_markup=kb)

    bot.register_next_step_handler_by_chat_id(chat_id, wallet_amount)


def _show(chat_id, screen_id, text, kb):
    """پیام صفحه‌ی فعلی رو ادیت می‌کنه؛ اگه نشد پیام جدید می‌فرسته."""
    if screen_id:
        try:
            bot.edit_message_text(text, chat_id, screen_id, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass
    cc.show(chat_id, text, reply_markup=kb, parse_mode="HTML")


def wallet_amount(message):
    chat_id = message.chat.id
    cc.drop(message)  # عددی که کاربر تایپ کرده پاک بشه

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 انصراف و بازگشت", callback_data="wallet:menu"))
    screen_id = cc.get_screen(chat_id)

    try:
        raw = (message.text or "").replace(",", "").replace("٬", "").replace("،", "").replace(" ", "")
        amount = int(raw)
        if amount <= 0:
            raise ValueError
    except ValueError:
        _show(chat_id, screen_id, "❌ مبلغ نامعتبر است. دوباره وارد کن:", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, wallet_amount)
        return

    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")

    if not card:
        _show(chat_id, screen_id, "❌ پرداخت کارت به کارت تنظیم نشده.", kb)
        return

    if dc_has_codes():
        _topup_ask(chat_id, screen_id, amount, DC_ASK)
        return
    _topup_invoice(chat_id, message.from_user.id, screen_id, amount)


def _topup_ask(chat_id, screen_id, amount, text):
    kb = types.InlineKeyboardMarkup()
    kb.add(_ibtn("➡️ نه، ندارم", GREEN, callback_data=f"tp:no:{amount}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="wallet:menu"))
    _show(chat_id, screen_id, text, kb)
    bot.clear_step_handler_by_chat_id(chat_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _topup_code, amount)


def _topup_code(message, amount):
    chat_id, uid = message.chat.id, message.from_user.id
    text = (message.text or "").strip()
    if text.startswith("/") or (text and not text[0].isalnum()):
        bot.process_new_messages([message])  # دکمه‌ی منو یا دستور
        return
    cc.drop(message)
    screen_id = cc.get_screen(chat_id)
    code = None
    if text not in DC_NO:
        code = dc_find(text)
        if not code or dc_used(code["id"], uid):
            _topup_ask(chat_id, screen_id, amount,
                       "❌ این کد نامعتبر، منقضی یا قبلاً استفاده شده.\nدوباره بنویس، یا «نه، ندارم» رو بزن.")
            return
    _topup_invoice(chat_id, uid, screen_id, amount, code)


@bot.callback_query_handler(func=lambda c: c.data.startswith("tp:no:"))
def topup_no_code(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _topup_invoice(call.message.chat.id, call.from_user.id, call.message.message_id,
                   int(call.data.split(":")[2]))


def _topup_invoice(chat_id, telegram_id, screen_id, amount, code=None):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 انصراف و بازگشت", callback_data="wallet:menu"))
    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")
    if not card:
        _show(chat_id, screen_id, "❌ پرداخت کارت به کارت تنظیم نشده.", kb)
        return

    user_id = internal_user_id(telegram_id)

    # درخواست‌های در انتظارِ قبلیِ شارژ همین کاربر منقضی بشن (مبلغ یکتاشون آزاد میشه)
    db_execute(
        "UPDATE payments SET status='expired', updated_at=? "
        "WHERE user_id=? AND method='wallet' AND status='awaiting'",
        (now(), user_id)
    )
    db_execute("""
    INSERT INTO payments
    (user_id, plan_id, amount, method,
     status, created_at, updated_at)
    VALUES (?, NULL, ?, 'wallet', 'awaiting', ?, ?)
    """, (user_id, amount, now(), now()))
    payment_id = db_execute(
        "SELECT id FROM payments WHERE user_id=? AND method='wallet' "
        "AND status='awaiting' ORDER BY id DESC LIMIT 1",
        (user_id,), fetchone=True
    )["id"]

    # مبلغ یکتا فقط وقتی که تایید خودکار روشنه و گوشی آنلاینه؛
    # در غیر این صورت (یا اگه مبلغ آزاد پیدا نشد) None => حالت دستی با عکس رسید
    off = amount * code["percent"] // 100 if code else 0
    if code:
        db_execute("INSERT OR REPLACE INTO discount_uses (payment_id, code_id, user_id, off) "
                   "VALUES (?,?,?,?)", (payment_id, code["id"], user_id, off))
    pay_amount = prepare_card_payment(payment_id, amount - off)
    auto = pay_amount is not None

    # فاکتور ریالی (دقیقاً همون ظاهر فاکتور خرید پلن)
    text = invoice_text(
        payment_id, "شارژ کیف پول", amount,
        pay_amount if auto else amount, card, holder, auto,
    )
    _show(chat_id, screen_id, text, invoice_kb(payment_id, auto))

    bot.register_next_step_handler_by_chat_id(chat_id, wallet_receipt, amount, payment_id)


def wallet_receipt(message, amount, payment_id):
    chat_id = message.chat.id
    cc.drop(message)  # عکس/پیام کاربر پاک بشه

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 انصراف و بازگشت", callback_data="wallet:menu"))
    screen_id = cc.get_screen(chat_id)

    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment:
        _show(chat_id, screen_id, "❌ این درخواست دیگر معتبر نیست.", kb)
        return
    if payment["status"] == "approved":
        _show(chat_id, screen_id, "✅ شارژ کیف پولت قبلاً تأیید شده.", kb)
        return
    if payment["status"] == "expired":
        _show(chat_id, screen_id, "❌ این فاکتور لغو یا منقضی شده. دوباره شارژ رو شروع کن.", kb)
        return

    if not message.photo:
        _show(chat_id, screen_id, "❌ فقط تصویر رسید را ارسال کن.", kb)
        bot.register_next_step_handler_by_chat_id(chat_id, wallet_receipt, amount, payment_id)
        return

    db_execute(
        "UPDATE payments SET receipt_file_id=?, receipt_type='photo', "
        "status='pending', updated_at=? WHERE id=? AND status='awaiting'",
        (message.photo[-1].file_id, now(), payment_id)
    )

    # اگه همین لحظه خودکار تأیید شد یا درخواست منقضی شده بود، پیام اشتباه نشون ندیم
    payment = db_execute("SELECT * FROM payments WHERE id=?", (payment_id,), fetchone=True)
    if not payment or payment["status"] != "pending":
        if payment and payment["status"] == "approved":
            return  # پیام «شارژ شد» جداگانه برای کاربر فرستاده میشه
        _show(chat_id, screen_id, "❌ این درخواست دیگر معتبر نیست.", kb)
        return

    notify_admin_payment(payment)

    if _unique_of__handlers_wallet(payment):
        done_text = (
            "✅ رسید شارژ کیف پول ثبت شد.\n\n"
            "⏳ اگه واریز با مبلغ دقیق انجام شده باشه خودکار تأیید میشه، "
            "وگرنه منتظر تأیید مدیریت باشید."
        )
    else:
        done_text = (
            "✅ رسید شارژ کیف پول ثبت شد.\n\n"
            "⏳ منتظر تأیید مدیریت باشید."
        )

    ok_kb = types.InlineKeyboardMarkup()
    ok_kb.add(types.InlineKeyboardButton("🔙 بازگشت به کیف پول", callback_data="wallet:menu"))
    _show(chat_id, screen_id, done_text, ok_kb)


def _build_transaction_entries(user_id):
    """
    ادغام دو منبع:
    1) خریدهای کارت‌به‌کارت تأییدشده (جدول payments، method='manual')
    2) تراکنش‌های کیف‌پول (شارژ، خرید با موجودی و ...) از جدول transactions
    """
    manual_purchases = db_execute("""
    SELECT payments.*, plans.name AS plan_name
    FROM payments
    LEFT JOIN plans ON plans.id = payments.plan_id
    WHERE payments.user_id=? AND payments.status='approved' AND payments.method='manual'
    ORDER BY payments.updated_at DESC
    LIMIT 30
    """, (user_id,), fetchall=True) or []

    wallet_rows = db_execute("""
    SELECT * FROM transactions
    WHERE user_id=?
    ORDER BY created_at DESC
    LIMIT 30
    """, (user_id,), fetchall=True) or []

    entries = []

    for row in manual_purchases:
        date = row["updated_at"] or row["created_at"] or ""
        entries.append({
            "date": date,
            "text": (
                f"🧾 خرید پلن {row['plan_name'] or '---'} (کارت به کارت)\n"
                f"💰 -{row['amount']:,} تومان\n"
                f"📅 {date}\n"
                f"🔖 payment:{row['id']}\n"
            )
        })

    for row in wallet_rows:
        entries.append({
            "date": row["created_at"] or "",
            "text": (
                f"🧾 {row['description']}\n"
                f"💰 {row['amount']:,} تومان\n"
                f"📅 {row['created_at']}\n"
                f"🔖 {row['reference'] or '---'}\n"
            )
        })

    entries.sort(key=lambda e: e["date"], reverse=True)
    return entries[:30]


@bot.callback_query_handler(func=lambda call: call.data == "wallet_history")
def wallet_history(call):
    user_id = internal_user_id(call.from_user.id)
    entries = _build_transaction_entries(user_id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به کیف پول", callback_data="wallet:menu"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="wallet:back_main"))

    bot.answer_callback_query(call.id)

    if not entries:
        text = "📭 هنوز تراکنشی ثبت نشده."
    else:
        text = "\n".join(["📜 <b>تراکنش‌های کیف پول</b>\n"] + [e["text"] for e in entries])

    try:
        bot.edit_message_text(text, call.message.chat.id, call.message.message_id, reply_markup=kb, parse_mode="HTML")
    except Exception:
        cc.show(call.message.chat.id, text, reply_markup=kb, parse_mode="HTML")


# ============================================================
# TRANSACTIONS PAGE (from main user menu)
# ============================================================

@bot.message_handler(func=lambda m: m.text == "📜 تراکنش‌های من")
def my_transactions(message):
    cc.drop(message)
    user_id = internal_user_id(message.from_user.id)
    entries = _build_transaction_entries(user_id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="wallet:back_main"))

    if not entries:
        cc.show(message.chat.id, "📭 تراکنشی ندارید.", reply_markup=kb)
        return

    text = "\n".join(["📜 <b>تراکنش‌های من</b>\n"] + [e["text"] for e in entries])
    cc.show(message.chat.id, text, reply_markup=kb, parse_mode="HTML")
