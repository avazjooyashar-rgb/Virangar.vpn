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
from database import db_execute, now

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
    rial = to_rial(pay_toman if auto else base_toman)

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


def _now_dt():
    return _parse_dt(now()) or datetime.utcnow()


def _is_recent(created_at):
    dt = _parse_dt(created_at)
    if not dt:
        return False
    delta = _now_dt() - dt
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
            if dt and (_now_dt() - dt).total_seconds() < DUP_WINDOW_SEC:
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

        from handlers_payment import approve_payment_core, finish_receipt_screen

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
            bot.send_message(c.message.chat.id, _info_text(), parse_mode="HTML")
            return
        if action == "toggle":
            set_enabled(not is_enabled())
        try:
            bot.edit_message_text(
                _panel_text(),
                c.message.chat.id,
                c.message.message_id,
                reply_markup=_panel_markup(),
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
        from models import internal_user_id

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
