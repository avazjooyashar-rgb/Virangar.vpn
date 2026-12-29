import re
# ==================== admin_dashboard ====================
# داشبورد، کاربران، امنیت، وضعیت سیستم، بکاپ، تنظیمات
# هر صفحه: «بازگشت» و «منوی اصلی»
import html
import logging
import os
import shutil
import sqlite3
import tempfile
import threading
import time
from datetime import datetime, timedelta

from telebot import types

from config import bot, SUPER_ADMIN_ID
from core import (db_execute, now, get_setting, set_setting, get_user,
                  is_admin, is_superadmin, admin_only, admin_only_call,
                  admin_keyboard, _ibtn)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "virangarvpn.db")
STARTED = time.time()
PX_PENDING = {}


@bot.message_handler(commands=["admin"])
def admin_command(message):
    if not is_admin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ دسترسی ندارید.")
        return
    bot.send_message(message.chat.id, "👑 <b>پنل مدیریت VirangarVPN</b>",
                     reply_markup=admin_keyboard(), parse_mode="HTML")


def px_kb(rows=(), back=None):
    kb = types.InlineKeyboardMarkup()
    for row in rows:
        kb.row(*[types.InlineKeyboardButton(t, callback_data=d) for t, d in row])
    nav = [types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="px:main")]
    if back:
        nav.insert(0, types.InlineKeyboardButton("🔙 بازگشت", callback_data=back))
    kb.row(*nav)
    return kb


def px_show(chat_id, screen, message_id=None):
    text, kb = screen
    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
            return
        except Exception as e:
            if "not modified" in str(e):
                return
    bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")


def px_count(sql, args=()):
    return db_execute(sql, args, fetchone=True)["c"]


def px_revenue(days=None):
    sql = ("SELECT COALESCE(SUM(amount - COALESCE((SELECT off FROM discount_uses d "
           "WHERE d.payment_id=payments.id AND payments.method='wallet'),0)),0) c FROM payments WHERE status='approved'")
    if days is None:
        return px_count(sql)
    since = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    return px_count(sql + " AND created_at >= ?", (since,))


# ---------------- صفحه‌ها ----------------

def px_dash(uid):
    return ("📊 <b>داشبورد</b>\n\n"
            f"👥 کاربران: {px_count('SELECT COUNT(*) c FROM users')}\n"
            f"📦 سرویس فعال: {px_count('SELECT COUNT(*) c FROM services WHERE status=?', ('active',))}\n"
            f"🖥 پنل فعال: {px_count('SELECT COUNT(*) c FROM panels WHERE active=1')}\n"
            f"⏳ پرداخت در انتظار: {px_count('SELECT COUNT(*) c FROM payments WHERE status=?', ('pending',))}"),\
        px_kb([[("💰 گزارش درآمد", "px:income"), ("🔄 بروزرسانی", "px:dash")]])


def px_income(uid):
    return ("💰 <b>پرداخت‌های تأییدشده</b>\n\n"
            f"امروز: {px_revenue(1):,} تومان\n"
            f"۷ روز اخیر: {px_revenue(7):,} تومان\n"
            f"۳۰ روز اخیر: {px_revenue(30):,} تومان\n"
            f"کل: {px_revenue():,} تومان"), px_kb(back="px:dash")


def px_users(uid):
    return ("👥 <b>مدیریت کاربران</b>\n\n"
            f"کل کاربران: {px_count('SELECT COUNT(*) c FROM users')}\n"
            f"مسدود: {px_count('SELECT COUNT(*) c FROM users WHERE is_blocked=1')}"),\
        px_kb([[("🔍 جستجو", "px:search")],
               [("🆕 کاربران جدید", "px:list:new"), ("🚫 مسدودها", "px:list:blocked")]])


def px_list(kind):
    where = "WHERE is_blocked=1" if kind == "blocked" else ""
    users = db_execute(f"SELECT telegram_id, username FROM users {where} ORDER BY id DESC LIMIT 10",
                       fetchall=True)
    rows = [[(f"👤 {u['username'] or u['telegram_id']}", f"px:user:{u['telegram_id']}")] for u in users]
    title = "🚫 <b>کاربران مسدود</b>" if kind == "blocked" else "🆕 <b>آخرین کاربران</b>"
    if not rows:
        title += "\n\nموردی نیست."
    return title, px_kb(rows, "px:users")


def px_card(tg_id):
    u = get_user(tg_id)
    if not u:
        return "❌ کاربر پیدا نشد.", px_kb(back="px:users")
    services = px_count("SELECT COUNT(*) c FROM services WHERE user_id=?", (u["id"],))
    text = ("👤 <b>اطلاعات کاربر</b>\n\n"
            f"🆔 <code>{u['telegram_id']}</code>\n"
            f"👤 @{html.escape(u['username'] or '---')}\n"
            f"💰 موجودی: {u['balance']:,} تومان\n"
            f"📦 سرویس‌ها: {services}\n"
            f"📅 عضویت: {u['created_at']}\n"
            f"🚫 مسدود: {'بله' if u['is_blocked'] else 'خیر'}")
    rows = [[("✅ رفع مسدودی" if u["is_blocked"] else "🚫 مسدود کردن", f"px:block:{tg_id}"),
             ("✉️ ارسال پیام", f"px:msg:{tg_id}")],
            [("📦 سرویس‌ها", f"px:svc:{tg_id}"), ("💳 تغییر موجودی", f"px:bal:{tg_id}")]]
    return text, px_kb(rows, "px:users")


def px_services(tg_id):
    u = get_user(tg_id)
    items = db_execute("SELECT username, status, expires_at FROM services WHERE user_id=? "
                       "ORDER BY id DESC LIMIT 15", (u["id"],), fetchall=True)
    lines = [f"• <code>{html.escape(str(s['username']))}</code> | {s['status']} | {s['expires_at'] or '---'}"
             for s in items]
    return "📦 <b>سرویس‌های کاربر</b>\n\n" + ("\n".join(lines) or "سرویسی ندارد."),\
        px_kb(back=f"px:user:{tg_id}")


def px_security(uid):
    admins = db_execute("SELECT telegram_id FROM admins WHERE is_active=1", fetchall=True)
    lines = "\n".join(f"• <code>{a['telegram_id']}</code>" for a in admins)
    return (f"🛡 <b>امنیت</b>\n\n👑 مدیران فعال:\n{lines}\n\n"
            f"🚫 کاربران مسدود: {px_count('SELECT COUNT(*) c FROM users WHERE is_blocked=1')}"),\
        px_kb([[("🚫 لیست مسدودها", "px:list:blocked")]])


def px_status(uid):
    mem = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, value = line.split(":")
            mem[key] = int(value.split()[0])
    disk = shutil.disk_usage("/")
    up = int(time.time() - STARTED)
    return ("🔧 <b>وضعیت سیستم</b>\n\n"
            f"🧠 رم: {100 - mem['MemAvailable'] * 100 / mem['MemTotal']:.0f}%\n"
            f"💽 دیسک: {disk.used * 100 / disk.total:.0f}%\n"
            f"⚙️ بار CPU: {os.getloadavg()[0]:.2f}\n"
            f"🤖 آپتایم ربات: {up // 86400} روز و {up % 86400 // 3600} ساعت\n"
            f"🗄 دیتابیس: {os.path.getsize(DB_PATH) / 1048576:.2f} MB\n"
            f"🕒 {datetime.now():%H:%M:%S}"),\
        px_kb([[("🖥 وضعیت پنل‌ها", "px:panels"), ("🔄 بروزرسانی", "px:status")]])


def px_panels(uid):
    panels = db_execute("SELECT name, status, active FROM panels ORDER BY id", fetchall=True)
    lines = [f"{'🟢' if p['status'] == 'online' else '🔴'} {html.escape(p['name'])}"
             f"{'' if p['active'] else ' (غیرفعال)'}" for p in panels]
    return "🖥 <b>وضعیت پنل‌ها (آخرین تست)</b>\n\n" + ("\n".join(lines) or "پنلی نیست."),\
        px_kb(back="px:status")


def px_backup(uid):
    auto = get_setting("auto_backup_on", "0") == "1"
    return ("💾 <b>بکاپ</b>\n\n"
            f"بکاپ خودکار روزانه: {'✅ روشن' if auto else '❌ خاموش'}\n"
            f"آخرین بکاپ خودکار: {get_setting('auto_backup_last', '') or '---'}"),\
        px_kb([[("📥 دریافت بکاپ الان", "px:getbackup")],
               [("خاموش کردن خودکار" if auto else "روشن کردن خودکار", "px:auto")]])


def px_settings(uid):
    maint = get_setting("maintenance_mode", "0") == "1"
    welcome = get_setting("welcome_text", "") or "پیش‌فرض"
    return ("⚙️ <b>تنظیمات</b>\n\n"
            f"🛠 حالت تعمیرات: {'✅ روشن' if maint else '❌ خاموش'}\n"
            f"🎧 آیدی پشتیبانی: {html.escape(get_setting('support_username', '') or '---')}\n"
            f"👋 متن خوش‌آمد: {html.escape(welcome[:80])}"),\
        px_kb([[("🛠 خاموش کردن تعمیرات" if maint else "🛠 روشن کردن تعمیرات", "px:maint")],
               [("🎧 آیدی پشتیبانی", "px:set:support_username"), ("👋 متن خوش‌آمد", "px:set:welcome_text")]])


# ---------------- کد تخفیف ----------------

DC_SHORTCUTS = {0: "🛒 خرید VPN", 3: "👛 کیف پول", 1: "🔐 سرویس‌های من"}  # اندیس MENU_SHORTCUTS
DC_DRAFT = {}
DC_COLORS = {"success": "🟢 سبز", "primary": "🔵 آبی", "danger": "🔴 قرمز", "": "⚪️ بی‌رنگ"}


def px_discounts(uid):
    codes = db_execute("SELECT * FROM discount_codes ORDER BY id DESC LIMIT 15", fetchall=True)
    rows = [[("➕ ساخت کد جدید", "px:dcnew")]]
    for c in codes:
        icon = "🟢" if c["active"] and c["expires_at"] > now() else "🔴"
        rows.append([(f"{icon} {c['code']} ({c['percent']}٪)", f"px:dccode:{c['id']}")])
    return "🎟 <b>مدیریت کد تخفیف</b>", px_kb(rows)


def px_dccode(code_id):
    c = db_execute("SELECT * FROM discount_codes WHERE id=?", (code_id,), fetchone=True)
    if not c:
        return "❌ کد پیدا نشد.", px_kb(back="px:discounts")
    used = px_count("SELECT COUNT(*) c FROM discount_uses d JOIN payments p ON p.id=d.payment_id "
                    "WHERE d.code_id=? AND p.status='approved'", (code_id,))
    left = datetime.strptime(c["expires_at"], "%Y-%m-%d %H:%M:%S") - datetime.utcnow()
    hours = max(0, int(left.total_seconds() // 3600))
    mins = max(0, int(left.total_seconds() % 3600 // 60)) if left.total_seconds() > 0 else 0
    text = (f"🎟 <code>{html.escape(c['code'])}</code>\n\n"
            f"درصد: {c['percent']}٪\n"
            f"زمان باقی‌مانده: {hours} ساعت و {mins} دقیقه\n"
            f"وضعیت: {'فعال' if c['active'] else 'غیرفعال'}\n"
            f"سهم هر نفر: {c['per_user']} بار\n"
            f"ظرفیت کل: {c['max_total'] or 'بدون محدودیت'}\n"
            f"استفاده‌ی موفق: {used}")
    return text, px_kb([[("📢 ارسال پیام (کاربران / کانال)", f"px:dcsend:{code_id}")],
                        [("⏳ اعتبار", f"px:dcedit:hours-{code_id}"), ("👤 سهم هر نفر", f"px:dcedit:per_user-{code_id}"),
                         ("👥 ظرفیت کل", f"px:dcedit:max_total-{code_id}")],
                        [("⏸ غیرفعال" if c["active"] else "▶️ فعال", f"px:dctoggle:{code_id}"),
                         ("🗑 حذف", f"px:dcdel:{code_id}")]], "px:discounts")


def px_dcpost(code_id):
    """پست آماده؛ چیزی لازم نیست تایپ بشه."""
    c = db_execute("SELECT * FROM discount_codes WHERE id=?", (code_id,), fetchone=True)
    left = (datetime.strptime(c["expires_at"], "%Y-%m-%d %H:%M:%S") - datetime.utcnow()).total_seconds()
    offer = (f"🔥 تخفیف: <b>{c['percent']}٪</b>\n"
             f"⏳ اعتبار: <b>{max(1, round(left / 3600))} ساعت</b>\n"
             f"🎟 کد تخفیف: <code>{html.escape(c['code'])}</code>")
    # کادر فقط برای کپشن خود ادمینه
    caption = get_setting("promo_caption", "")
    return f"<blockquote>{caption}</blockquote>\n\n{offer}" if caption else offer


def px_dcopen(chat_id, code_id):
    old = DC_DRAFT.get(chat_id, {})
    for key in ("sample", "panel"):
        if old.get(key):
            try:
                bot.delete_message(chat_id, old[key])
            except Exception:
                pass
    draft = {"code_id": code_id, "text": px_dcpost(code_id), "buttons": [0],
             "photo": get_setting("promo_photo", "") or None}
    DC_DRAFT[chat_id] = draft
    kb = types.InlineKeyboardMarkup()
    kb.add(_ibtn("🛒 خرید VPN", get_setting("promo_button_color", "success"), callback_data="go_menu:0"))
    if draft["photo"]:
        sample = bot.send_photo(chat_id, draft["photo"], caption=draft["text"], reply_markup=kb, parse_mode="HTML")
    else:
        sample = bot.send_message(chat_id, draft["text"], reply_markup=kb, parse_mode="HTML")
    draft["sample"] = sample.message_id

    color = DC_COLORS.get(get_setting("promo_button_color", "success"), "⚪️ بی‌رنگ")
    rows = [[("📣 کانال " + get_setting("promo_channel", ""), "px:dcch"), ("👥 کاربران", "px:dcgo")],
            [("🖼 " + ("تغییر عکس" if draft["photo"] else "گذاشتن عکس"), "px:dcphoto"), ("🎨 " + color, "px:dccolor")]]
    has_caption = bool(get_setting("promo_caption", ""))
    rows.append([("✍️ " + ("تغییر کپشن" if has_caption else "نوشتن کپشن"), "px:dccap")]
                + ([("🗑 حذف کپشن", "px:dcnocap")] if has_caption else []))
    extra = []
    if draft["photo"]:
        extra.append(("🗑 حذف عکس", "px:dcnophoto"))
    if get_setting("promo_channel", ""):
        extra.append(("✏️ تغییر کانال", "px:dcchset"))
    if extra:
        rows.append(extra)
    draft["panel"] = bot.send_message(chat_id, "👆 همین ارسال بشه؟",
                                      reply_markup=px_kb(rows, f"px:dccode:{code_id}")).message_id


def px_promo_send(target, draft, kb):
    if draft.get("photo"):
        bot.send_photo(target, draft["photo"], caption=draft["text"], reply_markup=kb, parse_mode="HTML")
    else:
        bot.send_message(target, draft["text"], reply_markup=kb, parse_mode="HTML")


def px_to_channel(draft):
    link = f"https://t.me/{bot.get_me().username}"
    kb = types.InlineKeyboardMarkup()
    kb.add(_ibtn("🛒 خرید از ربات", get_setting("promo_button_color", "success"), url=link))
    px_promo_send(get_setting("promo_channel", ""), draft, kb)


def px_dcbroadcast(admin_chat, draft):
    kb = types.InlineKeyboardMarkup()
    for i in draft["buttons"]:
        kb.add(_ibtn(DC_SHORTCUTS[i], get_setting("promo_button_color", "success"),
                    callback_data=f"go_menu:{i}"))
    sent = failed = 0
    for u in db_execute("SELECT telegram_id FROM users WHERE is_blocked=0", fetchall=True):
        try:
            px_promo_send(u["telegram_id"], draft, kb)
            sent += 1
        except Exception:
            failed += 1
        time.sleep(0.05)
    bot.send_message(admin_chat, f"✅ ارسال تمام شد.\nموفق: {sent} | ناموفق: {failed}",
                     reply_markup=px_kb(back="px:discounts"))


PX_SCREENS = {"dash": px_dash, "income": px_income, "users": px_users, "security": px_security,
              "status": px_status, "panels": px_panels, "backup": px_backup, "settings": px_settings,
              "discounts": px_discounts}
PX_BUTTONS = {"📊 داشبورد": "dash", "👥 کاربران": "users", "🛡 امنیت": "security",
              "🔧 وضعیت سیستم": "status", "💾 Backup / Restore": "backup", "⚙️ تنظیمات": "settings",
              "🎟 کد تخفیف": "discounts"}
PX_SUPER = {"dccap", "dcnocap", "dcphoto", "dcnophoto", "dccolor", "dcedit", "dcch", "dcchset", "discounts", "dcnew", "dccode", "dctoggle", "dcdel", "dcsend", "dcbtn", "dcgo", "backup", "settings", "getbackup", "auto", "maint", "set", "bal", "balok", "block"}


@bot.message_handler(func=lambda m: m.text in PX_BUTTONS)
@admin_only
def px_open(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    name = PX_BUTTONS[message.text]
    if name in PX_SUPER and not is_superadmin(message.from_user.id):
        bot.send_message(message.chat.id, "⛔ فقط سوپر ادمین.")
        return
    px_show(message.chat.id, PX_SCREENS[name](message.from_user.id))


# ---------------- بکاپ ----------------

def px_send_backup(chat_id):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, f"backup_{datetime.now():%Y-%m-%d_%H-%M}.db")
        src, dst = sqlite3.connect(DB_PATH), sqlite3.connect(path)
        try:
            src.backup(dst)
        finally:
            src.close()
            dst.close()
        with open(path, "rb") as f:
            bot.send_document(chat_id, f, caption="💾 بکاپ دیتابیس. برای کسی فوروارد نکن.")


def px_auto_backup_loop():
    while True:
        time.sleep(600)
        try:
            if get_setting("auto_backup_on", "0") != "1":
                continue
            today = f"{datetime.now():%Y-%m-%d}"
            if get_setting("auto_backup_last", "") != today:
                px_send_backup(SUPER_ADMIN_ID)
                set_setting("auto_backup_last", today)
        except Exception:
            logging.exception("auto backup failed")


threading.Thread(target=px_auto_backup_loop, daemon=True).start()


# ---------------- ورودی‌های متنی ----------------

def px_input(message, action, arg):
    chat_id, text = message.chat.id, (message.text or "").strip()
    if not is_admin(message.from_user.id):
        return
    if text.startswith("/") or text in PX_BUTTONS:
        bot.process_new_messages([message])
        return

    def again(error, back):
        msg = bot.send_message(chat_id, error, reply_markup=px_kb(back=back))
        bot.register_next_step_handler(msg, px_input, action, arg)

    if action == "search":
        name = text.lstrip("@")
        row = db_execute("SELECT telegram_id FROM users WHERE CAST(telegram_id AS TEXT)=? "
                         "OR LOWER(username)=LOWER(?)", (name, name), fetchone=True)
        if not row:
            return again("❌ پیدا نشد. دوباره بفرست:", "px:users")
        px_show(chat_id, px_card(row["telegram_id"]))
    elif action == "msg":
        if not text:
            return again("❌ فقط متن بفرست:", f"px:user:{arg}")
        try:
            bot.send_message(int(arg), "📩 پیام از مدیریت:\n\n" + html.escape(text), parse_mode="HTML")
            result = "✅ ارسال شد."
        except Exception:
            result = "❌ ارسال نشد (شاید ربات را بلاک کرده)."
        bot.send_message(chat_id, result, reply_markup=px_kb(back=f"px:user:{arg}"))
    elif action == "bal":
        try:
            amount = int(text.replace(",", ""))
        except ValueError:
            return again("❌ فقط عدد (مثلاً 50000 یا 50000-):".replace("50000-", "-50000"), f"px:user:{arg}")
        PX_PENDING[chat_id] = (int(arg), amount)
        px_show(chat_id, (f"موجودی کاربر <code>{arg}</code> به اندازه‌ی <b>{amount:,}</b> تومان تغییر کند؟",
                          px_kb([[("✅ تأیید", "px:balok")]], f"px:user:{arg}")))
    elif action == "dccode":
        code = text.upper()
        if not code or " " in code or len(code) > 30:
            return again("❌ کد باید بدون فاصله و حداکثر ۳۰ حرف باشه:", "px:discounts")
        if db_execute("SELECT id FROM discount_codes WHERE code=?", (code,), fetchone=True):
            return again("❌ این کد قبلاً ساخته شده. یکی دیگه بفرست:", "px:discounts")
        msg = bot.send_message(chat_id, "⏱ چند ساعت معتبر باشه؟ (فقط عدد)",
                               reply_markup=px_kb(back="px:discounts"))
        bot.register_next_step_handler(msg, px_input, "dchours", code)
    elif action == "dchours":
        if not text.isdigit() or not 1 <= int(text) <= 8760:
            return again("❌ عدد ساعت رو بفرست (۱ تا ۸۷۶۰):", "px:discounts")
        msg = bot.send_message(chat_id, "٪ چند درصد تخفیف؟ (۱ تا ۹۹)",
                               reply_markup=px_kb(back="px:discounts"))
        bot.register_next_step_handler(msg, px_input, "dcpercent", (arg, int(text)))
    elif action == "dcpercent":
        if not text.isdigit() or not 1 <= int(text) <= 99:
            return again("❌ یه عدد بین ۱ تا ۹۹ بفرست:", "px:discounts")
        code, hours = arg
        expires = (datetime.utcnow() + timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        db_execute("INSERT INTO discount_codes (code, percent, expires_at, created_at) VALUES (?,?,?,?)",
                   (code, int(text), expires, now()))
        row = db_execute("SELECT id FROM discount_codes WHERE code=?", (code,), fetchone=True)
        px_show(chat_id, px_dccode(row["id"]))
    elif action == "dccap":
        if not text:
            return again("❌ متن بفرست:", f"px:dccode:{arg}")
        if len(text) > 850:
            return again("❌ کپشن طولانیه (حداکثر ۸۵۰ حرف):", f"px:dccode:{arg}")
        caption = message.html_text.replace("<blockquote>", "").replace("</blockquote>", "")
        set_setting("promo_caption", caption.replace("<blockquote expandable>", ""))
        px_dcopen(chat_id, int(arg))
    elif action == "dcphoto":
        if not message.photo:
            return again("❌ عکس بفرست:", f"px:dccode:{arg}")
        set_setting("promo_photo", message.photo[-1].file_id)
        px_dcopen(chat_id, int(arg))
    elif action == "dcedit":
        field, code_id = arg.split("-")
        if not text.isdigit() or (int(text) < 1 and field != "max_total"):
            return again("❌ عدد معتبر بفرست:", f"px:dccode:{code_id}")
        if field == "hours":
            field, value = "expires_at", (datetime.utcnow() + timedelta(hours=min(int(text), 8760))
                                          ).strftime("%Y-%m-%d %H:%M:%S")
        else:
            value = int(text)
        if field in ("expires_at", "per_user", "max_total"):
            db_execute(f"UPDATE discount_codes SET {field}=? WHERE id=?", (value, int(code_id)))
        px_show(chat_id, px_dccode(int(code_id)))
    elif action == "dcchannel":
        channel = text if text.startswith(("@", "-100")) else "@" + text.split("/")[-1]
        set_setting("promo_channel", channel)
        if chat_id in DC_DRAFT:
            px_dcopen(chat_id, DC_DRAFT[chat_id]["code_id"])
    elif action == "set":
        if not text:
            return again("❌ فقط متن بفرست:", "px:settings")
        set_setting(arg, "" if text == "-" else text)
        px_show(chat_id, px_settings(message.from_user.id))


# ---------------- دکمه‌ها ----------------

@bot.callback_query_handler(func=lambda c: c.data.startswith("px:"))
@admin_only_call
def px_callback(call):
    chat_id, mid, uid = call.message.chat.id, call.message.message_id, call.from_user.id
    parts = call.data.split(":")
    name, arg = parts[1], parts[2] if len(parts) > 2 else None
    bot.clear_step_handler_by_chat_id(chat_id)

    if name in PX_SUPER and not is_superadmin(uid):
        bot.answer_callback_query(call.id, "⛔ فقط سوپر ادمین", show_alert=True)
        return
    bot.answer_callback_query(call.id)

    def ask(prompt, action, value, back):
        px_show(chat_id, (prompt, px_kb(back=back)), mid)
        bot.register_next_step_handler(call.message, px_input, action, value)

    if name == "main":
        try:
            bot.delete_message(chat_id, mid)
        except Exception:
            pass
        bot.send_message(chat_id, "🏠 منوی مدیریت", reply_markup=admin_keyboard())
    elif name in PX_SCREENS:
        px_show(chat_id, PX_SCREENS[name](uid), mid)
    elif name == "list":
        px_show(chat_id, px_list(arg), mid)
    elif name == "user":
        px_show(chat_id, px_card(int(arg)), mid)
    elif name == "svc":
        px_show(chat_id, px_services(int(arg)), mid)
    elif name == "search":
        ask("🔍 آیدی عددی یا یوزرنیم کاربر را بفرست:", "search", None, "px:users")
    elif name == "msg":
        ask("✉️ متن پیام را بفرست:", "msg", arg, f"px:user:{arg}")
    elif name == "bal":
        ask("💳 مبلغ را بفرست. برای کم کردن، منفی بنویس (مثلاً <code>-20000</code>):",
            "bal", arg, f"px:user:{arg}")
    elif name == "set":
        ask("متن جدید را بفرست. برای خالی کردن / پیش‌فرض فقط <code>-</code> بفرست.",
            "set", arg, "px:settings")
    elif name == "dcnew":
        ask("🎟 اسم کد رو بفرست (مثلاً <code>OFF20</code>):", "dccode", None, "px:discounts")
    elif name == "dccode":
        px_show(chat_id, px_dccode(int(arg)), mid)
    elif name == "dctoggle":
        db_execute("UPDATE discount_codes SET active=1-active WHERE id=?", (int(arg),))
        px_show(chat_id, px_dccode(int(arg)), mid)
    elif name == "dcdel":
        db_execute("DELETE FROM discount_codes WHERE id=?", (int(arg),))
        px_show(chat_id, px_discounts(uid), mid)
    elif name == "dcsend":
        px_dcopen(chat_id, int(arg))
    elif name == "dcedit":
        field, code_id = arg.split("-")
        prompt = {"hours": "⏳ از الان چند ساعت معتبر باشه؟", "per_user": "👤 هر نفر چند بار استفاده کنه؟",
                  "max_total": "👥 کلاً چند بار استفاده بشه؟ (۰ یعنی بدون محدودیت)"}[field]
        ask(prompt, "dcedit", arg, f"px:dccode:{code_id}")
    elif name == "dccolor":
        if chat_id in DC_DRAFT:
            colors = list(DC_COLORS)
            current = get_setting("promo_button_color", "success")
            index = colors.index(current) if current in colors else 0
            set_setting("promo_button_color", colors[(index + 1) % len(colors)])
            px_dcopen(chat_id, DC_DRAFT[chat_id]["code_id"])
    elif name == "dcphoto":
        draft = DC_DRAFT.get(chat_id)
        if draft:
            ask("🖼 عکس رو بفرست. ذخیره می‌شه و دفعه‌های بعد خودش میاد.", "dcphoto", draft["code_id"],
                f"px:dccode:{draft['code_id']}")
    elif name == "dccap":
        draft = DC_DRAFT.get(chat_id)
        if draft:
            ask("✍️ کپشن رو بفرست. می‌ره داخل کادر.", "dccap", draft["code_id"],
                f"px:dccode:{draft['code_id']}")
    elif name == "dcnocap":
        draft = DC_DRAFT.get(chat_id)
        if draft:
            set_setting("promo_caption", "")
            px_dcopen(chat_id, draft["code_id"])
    elif name == "dcnophoto":
        draft = DC_DRAFT.get(chat_id)
        if draft:
            set_setting("promo_photo", "")
            px_dcopen(chat_id, draft["code_id"])
    elif name in ("dcch", "dcchset"):
        draft = DC_DRAFT.get(chat_id)
        if not draft:
            return
        if name == "dcchset" or not get_setting("promo_channel", ""):
            ask("📣 آیدی کانال رو بفرست (مثلاً <code>@mychannel</code>).\nقبلش ربات رو ادمین کانال کن.",
                "dcchannel", None, f"px:dccode:{draft['code_id']}")
            return
        try:
            px_to_channel(draft)
            result = "✅ تو کانال ارسال شد. از همون‌جا فوروارد کن."
        except Exception as e:
            result = "❌ ارسال نشد. ربات باید ادمین کانال باشه.\n" + html.escape(str(e)[:150])
        bot.send_message(chat_id, result, reply_markup=px_kb(back=f"px:dccode:{draft['code_id']}"),
                         parse_mode="HTML")
    elif name in ("dcgo",):
        draft = DC_DRAFT.get(chat_id)
        if not draft:
            return
        DC_DRAFT.pop(chat_id)
        px_show(chat_id, ("⏳ در حال ارسال...", px_kb(back="px:discounts")), mid)
        threading.Thread(target=px_dcbroadcast, args=(chat_id, draft), daemon=True).start()
    elif name == "block":
        if not is_superadmin(int(arg)):
            db_execute("UPDATE users SET is_blocked=1-is_blocked, updated_at=? WHERE telegram_id=?",
                       (now(), int(arg)))
        px_show(chat_id, px_card(int(arg)), mid)
    elif name == "balok":
        pending = PX_PENDING.pop(chat_id, None)
        if not pending:
            return
        target, amount = pending
        db_execute("UPDATE users SET balance=balance+?, updated_at=? WHERE telegram_id=? AND balance+?>=0",
                   (amount, now(), target, amount))
        logging.warning("balance change by %s: user=%s amount=%s", uid, target, amount)
        px_show(chat_id, px_card(target), mid)
    elif name == "getbackup":
        px_send_backup(uid)
    elif name in ("auto", "maint"):
        key = "auto_backup_on" if name == "auto" else "maintenance_mode"
        set_setting(key, "0" if get_setting(key, "0") == "1" else "1")
        px_show(chat_id, (px_backup if name == "auto" else px_settings)(uid), mid)


# ==================== admin_panels ====================
# ============================================================
# admin_panels.py
# مدیریت پنل‌های PasarGuard: افزودن، لیست، تست، فعال/غیرفعال، حذف
# + ویرایش نام/ظرفیت، نمایش و جابجایی پلن‌های هر پنل، تست دسته‌جمعی، صفحه‌بندی
# + کپی سریع پنل (همان اتصال، نام جدید) برای ساخت چند پنل روی یک سرور
# ============================================================

from telebot import types

from config import bot
from core import db_execute, now
from core import is_admin, is_superadmin
from core import admin_only
from core import pasarguard_test_panel


PANELS_PER_PAGE = 6


def admin_panels_home_keyboard():
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("➕ افزودن پنل", callback_data="panel_add"))
    kb.add(types.InlineKeyboardButton("📋 لیست پنل‌ها", callback_data="panel_list:0"))
    kb.add(types.InlineKeyboardButton("🔄 تست همه‌ی پنل‌ها", callback_data="panel_test_all"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی اصلی", callback_data="admin_main"))
    return kb


@bot.message_handler(func=lambda m: m.text == "🖥 مدیریت پنل‌ها")
@admin_only
def admin_panels(message):
    bot.send_message(
        message.chat.id,
        "🖥 <b>مدیریت پنل‌های PasarGuard</b>\n\n"
        "اتصال پنل‌ها از این قسمت مدیریت می‌شود.\n\n"
        "💡 نکته: می‌توانید چند پنل با آدرس/یوزرنیم/پسورد یکسان و نام‌های "
        "متفاوت بسازید (مثلاً یکی «تک‌کاربره ⚡️» و یکی «چندکاربره 🚀»)، "
        "یا از دکمه «📋 کپی این پنل» در جزئیات هر پنل استفاده کنید.",
        reply_markup=admin_panels_home_keyboard()
    )


@bot.callback_query_handler(func=lambda call: call.data == "panels_home")
def panels_home_callback(call):
    if not is_admin(call.from_user.id):
        return

    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    bot.answer_callback_query(call.id)

    try:
        bot.edit_message_text(
            "🖥 <b>مدیریت پنل‌های PasarGuard</b>\n\n"
            "اتصال پنل‌ها از این قسمت مدیریت می‌شود.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=admin_panels_home_keyboard()
        )
    except Exception:
        bot.send_message(
            call.message.chat.id,
            "🖥 <b>مدیریت پنل‌های PasarGuard</b>\n\n"
            "اتصال پنل‌ها از این قسمت مدیریت می‌شود.",
            reply_markup=admin_panels_home_keyboard()
        )


# ---------------- ADD PANEL WIZARD ----------------

def _step_keyboard(back_callback):
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=back_callback))
    kb.add(types.InlineKeyboardButton("❌ لغو و بازگشت به منوی پنل‌ها", callback_data="paneladd_cancel"))
    return kb


@bot.callback_query_handler(func=lambda call: call.data == "paneladd_cancel")
def panel_add_cancel(call):
    if not is_admin(call.from_user.id):
        return

    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    bot.answer_callback_query(call.id, "لغو شد.")

    try:
        bot.edit_message_text(
            "🖥 <b>مدیریت پنل‌های PasarGuard</b>\n\n"
            "اتصال پنل‌ها از این قسمت مدیریت می‌شود.",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=admin_panels_home_keyboard()
        )
    except Exception:
        bot.send_message(
            call.message.chat.id,
            "🖥 <b>مدیریت پنل‌های PasarGuard</b>\n\n"
            "اتصال پنل‌ها از این قسمت مدیریت می‌شود.",
            reply_markup=admin_panels_home_keyboard()
        )


@bot.callback_query_handler(func=lambda call: call.data == "panel_add")
def panel_add(call):
    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("❌ لغو و بازگشت به منوی پنل‌ها", callback_data="paneladd_cancel"))

    bot.send_message(
        call.message.chat.id,
        "🖥 نام پنل را ارسال کنید:\n\n"
        "💡 می‌توانید هر ایموجی دلخواهی را ابتدای نام بگذارید، خودِ ربات "
        "چیزی به نام پنل اضافه نمی‌کند.\n"
        "مثال: <code>⚡️ آلمان تک‌کاربره</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(call.message, panel_add_name)


@bot.callback_query_handler(func=lambda call: call.data == "paneladd_back_to_name")
def panel_add_back_to_name(call):
    if not is_admin(call.from_user.id):
        return

    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    bot.answer_callback_query(call.id)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("❌ لغو و بازگشت به منوی پنل‌ها", callback_data="paneladd_cancel"))

    bot.send_message(
        call.message.chat.id,
        "🖥 نام پنل را ارسال کنید:\n\n"
        "💡 می‌توانید هر ایموجی دلخواهی را ابتدای نام بگذارید.",
        reply_markup=kb,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(call.message, panel_add_name)


def panel_add_name(message):
    name = (message.text or "").strip()

    if not name:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("❌ لغو و بازگشت به منوی پنل‌ها", callback_data="paneladd_cancel"))
        msg = bot.send_message(message.chat.id, "❌ نام نمی‌تواند خالی باشد. دوباره نام پنل را ارسال کنید:", reply_markup=kb)
        bot.register_next_step_handler(msg, panel_add_name)
        return

    bot.send_message(
        message.chat.id,
        "🌐 آدرس پنل را با پروتکل و پورت ارسال کنید:\n"
        "مثال: <code>https://panel.example.com:8443</code>\n\n"
        "💡 وارد کردن آدرسی که قبلاً برای پنل دیگری استفاده شده کاملاً مجاز است — "
        "می‌توانید چند پنل با پلن‌بندی متفاوت روی یک سرور بسازید.",
        reply_markup=_step_keyboard("paneladd_back_to_name"),
        parse_mode="HTML"
    )
    bot.register_next_step_handler(message, panel_add_url, name)


def panel_add_url(message, name):
    url = (message.text or "").strip()

    if not url:
        msg = bot.send_message(
            message.chat.id,
            "❌ آدرس نمی‌تواند خالی باشد. دوباره آدرس پنل را ارسال کنید:",
            reply_markup=_step_keyboard("paneladd_back_to_name")
        )
        bot.register_next_step_handler(msg, panel_add_url, name)
        return

    bot.send_message(
        message.chat.id,
        "👤 یوزرنیم ادمین پنل را ارسال کنید:\n\n"
        "⚠️ باید یک ادمین <b>sudo</b> باشد نه اپراتور محدود، "
        "چون برای ساخت کاربر لازم است ربات به همه‌ی گروه‌های پنل دسترسی داشته باشد.",
        reply_markup=_step_keyboard("paneladd_back_to_name")
    )
    bot.register_next_step_handler(message, panel_add_username, name, url)


def panel_add_username(message, name, url):
    username = (message.text or "").strip()

    if not username:
        msg = bot.send_message(
            message.chat.id,
            "❌ یوزرنیم نمی‌تواند خالی باشد. دوباره ارسال کنید:",
            reply_markup=_step_keyboard("paneladd_back_to_name")
        )
        bot.register_next_step_handler(msg, panel_add_username, name, url)
        return

    bot.send_message(
        message.chat.id,
        "🔐 Password پنل را ارسال کنید:",
        reply_markup=_step_keyboard("paneladd_back_to_name")
    )
    bot.register_next_step_handler(message, panel_add_password, name, url, username)


def panel_add_password(message, name, url, username):
    password = (message.text or "").strip()

    if not password:
        msg = bot.send_message(
            message.chat.id,
            "❌ پسورد نمی‌تواند خالی باشد. دوباره ارسال کنید:",
            reply_markup=_step_keyboard("paneladd_back_to_name")
        )
        bot.register_next_step_handler(msg, panel_add_password, name, url, username)
        return

    _create_panel_and_test(message.chat.id, name, url, username, password)


def _create_panel_and_test(chat_id, name, url, username, password):
    """
    یک ردیف پنل جدید در دیتابیس می‌سازد و بلافاصله اتصالش را تست می‌کند.
    این تابع هم از ویزارد افزودن پنل و هم از قابلیت «کپی پنل» صدا زده می‌شود.
    """
    db_execute("""
    INSERT INTO panels
    (name, url, username, password,
     active, status, capacity,
     assigned_sales, created_at, updated_at)
    VALUES (?, ?, ?, ?, 1, 'unknown', 0, 0, ?, ?)
    """, (
        name, url, username, password, now(), now()
    ))

    panel = db_execute("""
    SELECT * FROM panels
    WHERE name=? AND url=? AND username=?
    ORDER BY id DESC LIMIT 1
    """, (name, url, username), fetchone=True)

    bot.send_message(chat_id, "⏳ در حال تست اتصال واقعی به پنل...")

    try:
        result = pasarguard_test_panel(panel)
    except Exception as e:
        db_execute(
            "UPDATE panels SET status=?, updated_at=? WHERE id=?",
            ("offline", now(), panel["id"])
        )
        bot.send_message(
            chat_id,
            "⚠️ <b>پنل به دیتابیس اضافه شد، اما هنگام تست اتصال خطای غیرمنتظره رخ داد.</b>\n\n"
            f"❌ جزئیات خطا: <code>{str(e)[:500]}</code>\n\n"
            "آدرس/یوزرنیم/پسورد را بررسی کن، سپس از منوی پنل روی «🔌 تست اتصال» بزن.",
            parse_mode="HTML"
        )
        render_panel_details(chat_id, panel["id"])
        return

    if result.get("success"):
        status = "online"
        db_execute("UPDATE panels SET status=?, updated_at=? WHERE id=?", (status, now(), panel["id"]))

        sudo_note = (
            "✅ ادمین sudo است."
            if result.get("is_sudo")
            else "⚠️ این ادمین sudo نیست — ممکن است ساخت سرویس با خطا مواجه شود."
        )

        bot.send_message(
            chat_id,
            "✅ <b>پنل با موفقیت اضافه و به آن متصل شد!</b>\n\n"
            f"👤 لاگین به‌عنوان: {result.get('admin_username', '---')}\n"
            f"{sudo_note}"
        )
    else:
        status = "offline"
        db_execute("UPDATE panels SET status=?, updated_at=? WHERE id=?", (status, now(), panel["id"]))

        bot.send_message(
            chat_id,
            "⚠️ <b>پنل به دیتابیس اضافه شد، اما اتصال ناموفق بود.</b>\n\n"
            f"❌ خطا: <code>{result.get('error', 'نامشخص')}</code>\n\n"
            "آدرس/یوزرنیم/پسورد رو بررسی کن و از منوی «🖥 مدیریت پنل‌ها» "
            "روی «🔌 تست اتصال» بزن تا دوباره امتحان کنی."
        )

    render_panel_details(chat_id, panel["id"])


# ---------------- LIST (with pagination) ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("panel_list:"))
def panel_list(call):
    if not is_admin(call.from_user.id):
        return

    page = int(call.data.split(":")[1])

    panels = db_execute("SELECT * FROM panels ORDER BY id", fetchall=True)

    if not panels:
        bot.answer_callback_query(call.id)
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="panels_home"))
        try:
            bot.edit_message_text(
                "📭 هنوز پنلی اضافه نشده.",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=kb
            )
        except Exception:
            bot.send_message(call.message.chat.id, "📭 هنوز پنلی اضافه نشده.", reply_markup=kb)
        return

    total_pages = max(1, (len(panels) + PANELS_PER_PAGE - 1) // PANELS_PER_PAGE)
    page = max(0, min(page, total_pages - 1))

    start = page * PANELS_PER_PAGE
    page_panels = panels[start:start + PANELS_PER_PAGE]

    kb = types.InlineKeyboardMarkup()

    for panel in page_panels:
        status = "🟢" if panel["active"] else "🔴"
        kb.add(
            types.InlineKeyboardButton(
                f"{status} {panel['name']}",
                callback_data=f"panel:{panel['id']}"
            )
        )

    nav_row = []

    if page > 0:
        nav_row.append(
            types.InlineKeyboardButton("◀️ قبلی", callback_data=f"panel_list:{page - 1}")
        )

    nav_row.append(
        types.InlineKeyboardButton(f"📄 {page + 1}/{total_pages}", callback_data="noop")
    )

    if page < total_pages - 1:
        nav_row.append(
            types.InlineKeyboardButton("بعدی ▶️", callback_data=f"panel_list:{page + 1}")
        )

    if len(nav_row) > 1:
        kb.row(*nav_row)

    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="panels_home"))

    try:
        bot.edit_message_text(
            "🖥 <b>پنل‌ها</b>",
            call.message.chat.id,
            call.message.message_id,
            reply_markup=kb
        )
    except Exception:
        bot.send_message(call.message.chat.id, "🖥 <b>پنل‌ها</b>", reply_markup=kb)

    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data == "noop")
def noop(call):
    bot.answer_callback_query(call.id)


# ---------------- DETAILS ----------------

def render_panel_details(chat_id, panel_id, message_id=None):
    panel = db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        return

    services_count = db_execute(
        "SELECT COUNT(*) c FROM services WHERE panel_id=?",
        (panel_id,), fetchone=True
    )["c"]

    plans = db_execute(
        "SELECT * FROM plans WHERE panel_id=? ORDER BY sort_order, id",
        (panel_id,), fetchall=True
    )

    # پنل‌های دیگری که دقیقاً همین آدرس را دارند (یعنی روی همین سرور فیزیکی‌اند)
    siblings = db_execute(
        "SELECT name FROM panels WHERE url=? AND id != ?",
        (panel["url"], panel_id), fetchall=True
    )

    text = (
        f"<b>{panel['name']}</b>\n\n"
        f"🆔 ID: {panel['id']}\n"
        f"🌐 URL: {panel['url']}\n"
        f"📌 وضعیت: {panel['status']}\n"
        f"👥 سرویس‌ها: {services_count}\n"
        f"📊 ظرفیت: {panel['capacity']}\n"
        f"🟢 فعال: {'بله' if panel['active'] else 'خیر'}\n"
    )

    if siblings:
        sibling_names = "، ".join(s["name"] for s in siblings)
        text += f"🔗 پنل‌های دیگر روی همین سرور: {sibling_names}\n"

    text += "\n"

    if plans:
        text += f"📦 <b>پلن‌های این پنل ({len(plans)}):</b>\n"

        for plan in plans:
            plan_active_services = db_execute(
                "SELECT COUNT(*) c FROM services WHERE plan_id=? AND status='active'",
                (plan["id"],), fetchone=True
            )["c"]

            plan_status = "🟢" if plan["active"] else "🔴"
            text += (
                f"{plan_status} {plan['name']} — "
                f"{plan['price']:,} تومان — "
                f"{plan_active_services} سرویس فعال\n"
            )
    else:
        text += "📦 هیچ پلنی به این پنل متصل نیست."

    kb = types.InlineKeyboardMarkup()

    kb.row(
        types.InlineKeyboardButton("✏️ تغییر نام", callback_data=f"panelrename:{panel_id}"),
        types.InlineKeyboardButton("📊 تغییر ظرفیت", callback_data=f"panelcap:{panel_id}")
    )

    kb.row(
        types.InlineKeyboardButton("🔌 تست اتصال", callback_data=f"paneltest:{panel_id}"),
        types.InlineKeyboardButton("🔄 فعال/غیرفعال", callback_data=f"paneltoggle:{panel_id}")
    )

    kb.add(
        types.InlineKeyboardButton(
            "📋 کپی این پنل با اسم جدید (همان سرور)",
            callback_data=f"panelclone:{panel_id}"
        )
    )

    if plans:
        kb.add(
            types.InlineKeyboardButton(
                "📦 مدیریت/جابجایی پلن‌ها", callback_data=f"panelplans:{panel_id}"
            )
        )

    kb.add(types.InlineKeyboardButton("🗑 حذف پنل", callback_data=f"paneldelete:{panel_id}"))
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت به لیست", callback_data="panel_list:0"))

    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
            return
        except Exception:
            pass

    bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")


@bot.callback_query_handler(func=lambda call: call.data.startswith("panelbackto:"))
def panel_back_to_details(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])

    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    bot.answer_callback_query(call.id)
    render_panel_details(call.message.chat.id, panel_id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("panel:"))
def panel_details(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    render_panel_details(call.message.chat.id, panel_id, call.message.message_id)
    bot.answer_callback_query(call.id)


# ---------------- CLONE PANEL (same connection, new name) ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("panelclone:"))
def panel_clone_start(call):
    """
    یک پنل جدید با همان آدرس/یوزرنیم/پسورد پنل مبدأ می‌سازد، فقط با
    نام دیگری که ادمین وارد می‌کند. برای ساخت مثلاً «تک‌کاربره» و
    «چندکاربره» روی یک سرور، بدون نیاز به وارد کردن دوباره‌ی اطلاعات
    اتصال.
    """
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    panel = db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        bot.answer_callback_query(call.id, "پنل پیدا نشد.", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{panel_id}"))

    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        f"📋 <b>کپی پنل «{panel['name']}»</b>\n\n"
        "آدرس/یوزرنیم/پسورد همین پنل استفاده می‌شود، فقط اسم جدید بدهید.\n\n"
        "💡 هر ایموجی دلخواهی را می‌توانید ابتدای نام بگذارید.\n"
        "مثال: <code>🚀 آلمان چندکاربره</code>",
        reply_markup=kb,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, panel_clone_save, panel_id)


def panel_clone_save(message, source_panel_id):
    new_name = (message.text or "").strip()

    if not new_name:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{source_panel_id}"))
        msg = bot.send_message(message.chat.id, "❌ نام نمی‌تواند خالی باشد. دوباره ارسال کنید:", reply_markup=kb)
        bot.register_next_step_handler(msg, panel_clone_save, source_panel_id)
        return

    source = db_execute("SELECT * FROM panels WHERE id=?", (source_panel_id,), fetchone=True)

    if not source:
        bot.send_message(message.chat.id, "❌ پنل مبدأ دیگر وجود ندارد.")
        return

    _create_panel_and_test(
        message.chat.id,
        new_name,
        source["url"],
        source["username"],
        source["password"]
    )


# ---------------- RENAME PANEL ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("panelrename:"))
def panel_rename_start(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    panel = db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        bot.answer_callback_query(call.id, "پنل پیدا نشد.", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{panel_id}"))

    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        f"✏️ نام فعلی: <b>{panel['name']}</b>\n\nنام جدید پنل را ارسال کنید:\n\n"
        "💡 هر ایموجی دلخواهی را می‌توانید ابتدای نام بگذارید.",
        reply_markup=kb,
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, panel_rename_save, panel_id)


def panel_rename_save(message, panel_id):
    new_name = (message.text or "").strip()

    if not new_name:
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{panel_id}"))
        msg = bot.send_message(message.chat.id, "❌ نام نمی‌تواند خالی باشد. دوباره ارسال کنید:", reply_markup=kb)
        bot.register_next_step_handler(msg, panel_rename_save, panel_id)
        return

    db_execute(
        "UPDATE panels SET name=?, updated_at=? WHERE id=?",
        (new_name, now(), panel_id)
    )

    bot.send_message(message.chat.id, f"✅ نام پنل به «{new_name}» تغییر کرد.")
    render_panel_details(message.chat.id, panel_id)


# ---------------- EDIT CAPACITY ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("panelcap:"))
def panel_capacity_start(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    panel = db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        bot.answer_callback_query(call.id, "پنل پیدا نشد.", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{panel_id}"))

    bot.answer_callback_query(call.id)
    msg = bot.send_message(
        call.message.chat.id,
        f"📊 ظرفیت فعلی: <b>{panel['capacity']}</b>\n\nظرفیت جدید را به‌صورت عدد ارسال کنید:",
        reply_markup=kb
    )
    bot.register_next_step_handler(msg, panel_capacity_save, panel_id)


def panel_capacity_save(message, panel_id):
    text = (message.text or "").strip()

    if not text.isdigit():
        kb = types.InlineKeyboardMarkup()
        kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panelbackto:{panel_id}"))
        msg = bot.send_message(message.chat.id, "❌ لطفاً فقط عدد ارسال کنید.", reply_markup=kb)
        bot.register_next_step_handler(msg, panel_capacity_save, panel_id)
        return

    db_execute(
        "UPDATE panels SET capacity=?, updated_at=? WHERE id=?",
        (int(text), now(), panel_id)
    )

    bot.send_message(message.chat.id, f"✅ ظرفیت به {text} تغییر کرد.")
    render_panel_details(message.chat.id, panel_id)


# ---------------- PLANS PER PANEL / MOVE PLAN ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("panelplans:"))
def panel_plans_list(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])

    plans = db_execute(
        "SELECT * FROM plans WHERE panel_id=? ORDER BY sort_order, id",
        (panel_id,), fetchall=True
    )

    if not plans:
        bot.answer_callback_query(call.id, "این پنل پلنی ندارد.", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup()

    for plan in plans:
        status = "🟢" if plan["active"] else "🔴"
        kb.add(
            types.InlineKeyboardButton(
                f"{status} {plan['name']} ({plan['price']:,} ت)",
                callback_data=f"planmove:{plan['id']}:{panel_id}"
            )
        )

    kb.add(types.InlineKeyboardButton("⬅️ بازگشت", callback_data=f"panel:{panel_id}"))

    bot.send_message(
        call.message.chat.id,
        "📦 روی پلنی که می‌خواهید به پنل دیگری منتقل کنید بزنید:",
        reply_markup=kb
    )
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("planmove:"))
def panel_plan_move_targets(call):
    if not is_admin(call.from_user.id):
        return

    _, plan_id, from_panel_id = call.data.split(":")
    plan_id, from_panel_id = int(plan_id), int(from_panel_id)

    plan = db_execute("SELECT * FROM plans WHERE id=?", (plan_id,), fetchone=True)

    if not plan:
        bot.answer_callback_query(call.id, "پلن پیدا نشد.", show_alert=True)
        return

    other_panels = db_execute(
        "SELECT * FROM panels WHERE id != ? ORDER BY name",
        (from_panel_id,), fetchall=True
    )

    if not other_panels:
        bot.answer_callback_query(call.id, "پنل دیگری برای انتقال وجود ندارد.", show_alert=True)
        return

    kb = types.InlineKeyboardMarkup()

    for p in other_panels:
        kb.add(
            types.InlineKeyboardButton(
                p["name"],
                callback_data=f"planmoveto:{plan_id}:{p['id']}:{from_panel_id}"
            )
        )

    kb.add(types.InlineKeyboardButton("⬅️ انصراف", callback_data=f"panelplans:{from_panel_id}"))

    bot.send_message(
        call.message.chat.id,
        f"📦 پلن «{plan['name']}» را به کدام پنل منتقل کنم؟",
        reply_markup=kb
    )
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("planmoveto:"))
def panel_plan_move_confirm(call):
    if not is_admin(call.from_user.id):
        return

    _, plan_id, to_panel_id, from_panel_id = call.data.split(":")
    plan_id, to_panel_id, from_panel_id = int(plan_id), int(to_panel_id), int(from_panel_id)

    db_execute(
        "UPDATE plans SET panel_id=? WHERE id=?",
        (to_panel_id, plan_id)
    )

    to_panel = db_execute("SELECT name FROM panels WHERE id=?", (to_panel_id,), fetchone=True)

    bot.answer_callback_query(call.id, f"✅ پلن به پنل «{to_panel['name']}» منتقل شد.", show_alert=True)
    render_panel_details(call.message.chat.id, to_panel_id)


# ---------------- TEST / TOGGLE / DELETE ----------------

@bot.callback_query_handler(func=lambda call: call.data.startswith("paneltest:"))
def panel_test(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    panel = db_execute("SELECT * FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        return

    try:
        result = pasarguard_test_panel(panel)
    except Exception as e:
        db_execute("UPDATE panels SET status=?, updated_at=? WHERE id=?", ("offline", now(), panel_id))
        bot.answer_callback_query(
            call.id,
            f"خطای غیرمنتظره در تست اتصال: {str(e)[:200]}",
            show_alert=True
        )
        render_panel_details(call.message.chat.id, panel_id, call.message.message_id)
        return

    status = "online" if result.get("success") else "offline"

    db_execute("UPDATE panels SET status=?, updated_at=? WHERE id=?", (status, now(), panel_id))

    if result.get("success"):
        sudo_text = "sudo ✅" if result.get("is_sudo") else "sudo ❌ (اپراتور محدود)"

        bot.answer_callback_query(
            call.id,
            f"اتصال موفق بود ✅\n"
            f"ادمین: {result.get('admin_username', '---')}\n"
            f"{sudo_text}",
            show_alert=True
        )
    else:
        bot.answer_callback_query(call.id, f"اتصال ناموفق: {result.get('error', 'نامشخص')}", show_alert=True)

    render_panel_details(call.message.chat.id, panel_id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data == "panel_test_all")
def panel_test_all(call):
    if not is_admin(call.from_user.id):
        return

    panels = db_execute("SELECT * FROM panels", fetchall=True)

    if not panels:
        bot.answer_callback_query(call.id, "پنلی وجود ندارد.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    status_msg = bot.send_message(call.message.chat.id, f"⏳ در حال تست {len(panels)} پنل...")

    online, offline = 0, 0
    lines = []

    for panel in panels:
        try:
            result = pasarguard_test_panel(panel)
        except Exception as e:
            result = {"success": False, "error": f"خطای غیرمنتظره: {str(e)[:100]}"}

        status = "online" if result.get("success") else "offline"

        db_execute("UPDATE panels SET status=?, updated_at=? WHERE id=?", (status, now(), panel["id"]))

        if result.get("success"):
            online += 1
            lines.append(f"🟢 {panel['name']} — آنلاین")
        else:
            offline += 1
            lines.append(f"🔴 {panel['name']} — آفلاین ({result.get('error', 'نامشخص')[:60]})")

    summary = (
        f"✅ تست تمام پنل‌ها انجام شد.\n\n"
        f"🟢 آنلاین: {online} | 🔴 آفلاین: {offline}\n\n" +
        "\n".join(lines)
    )

    try:
        bot.edit_message_text(summary, status_msg.chat.id, status_msg.message_id)
    except Exception:
        bot.send_message(call.message.chat.id, summary)


@bot.callback_query_handler(func=lambda call: call.data.startswith("paneltoggle:"))
def panel_toggle(call):
    if not is_admin(call.from_user.id):
        return

    panel_id = int(call.data.split(":")[1])
    panel = db_execute("SELECT active FROM panels WHERE id=?", (panel_id,), fetchone=True)

    if not panel:
        return

    new_status = 0 if panel["active"] else 1

    db_execute("UPDATE panels SET active=?, updated_at=? WHERE id=?", (new_status, now(), panel_id))
    bot.answer_callback_query(call.id, "تغییر کرد ✅")
    render_panel_details(call.message.chat.id, panel_id, call.message.message_id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("paneldelete:"))
def panel_delete(call):
    if not is_superadmin(call.from_user.id):
        bot.answer_callback_query(call.id, "فقط سوپرادمین می‌تواند پنل را حذف کند.", show_alert=True)
        return

    panel_id = int(call.data.split(":")[1])

    linked_plans = db_execute(
        "SELECT COUNT(*) c FROM plans WHERE panel_id=?",
        (panel_id,), fetchone=True
    )["c"]

    if linked_plans:
        bot.answer_callback_query(
            call.id,
            f"⚠️ این پنل {linked_plans} پلن متصل دارد. اول پلن‌ها را جابجا یا حذف کنید.",
            show_alert=True
        )
        return

    db_execute("DELETE FROM panels WHERE id=?", (panel_id,))
    bot.answer_callback_query(call.id, "پنل حذف شد 🗑")
    bot.send_message(call.message.chat.id, "✅ پنل حذف شد.")


# ==================== admin_plans ====================
# ============================================================
# admin_plans.py
# مدیریت کامل پلن‌های VPN + پلن‌های افزایش حجم توسط ادمین / سوپر ادمین
# ============================================================

import traceback

from telebot import types

from config import bot
from core import db_execute, now
from core import is_admin
from core import admin_only


# ============================================================
# TEMPORARY PLAN CREATION STATE (پلن‌های خرید)
# ============================================================

PLAN_CREATION = {}


def get_state(user_id):
    if user_id not in PLAN_CREATION:
        PLAN_CREATION[user_id] = {
            "step": None,
            "data": {}
        }
    return PLAN_CREATION[user_id]


def clear_state(user_id):
    PLAN_CREATION.pop(user_id, None)


def is_editing(state):
    """
    True اگر داریم یک فیلد از یک پلنِ از قبل موجود را ویرایش می‌کنیم
    (نه اینکه در حال ساخت پلن جدید هستیم).
    """
    return bool(state.get("data", {}).get("editing_plan_id"))


# ============================================================
# KEYBOARDS
# ============================================================

def back_keyboard(callback_data="plan_admin_back"):
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data=callback_data
        )
    )
    return kb


def plans_main_keyboard():
    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "➕ افزودن پلن",
            callback_data="plan_admin_add"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "📋 لیست پلن‌ها",
            callback_data="plan_admin_list"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "⚡️ پلن‌های افزایش حجم",
            callback_data="renewal_admin_home"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="admin_main"
        )
    )

    return kb


# ============================================================
# MAIN PLAN MENU
# ============================================================

@bot.message_handler(func=lambda m: m.text == "💎 مدیریت پلن‌های VPN")
@admin_only
def admin_plans(message):

    plans = db_execute(
        """
        SELECT *
        FROM plans
        ORDER BY sort_order ASC, id ASC
        """,
        fetchall=True
    )

    text = "💎 <b>مدیریت پلن‌های VPN</b>\n\n"

    if not plans:
        text += "❌ هنوز هیچ پلنی ساخته نشده است."
    else:
        text += f"📦 تعداد پلن‌ها: <b>{len(plans)}</b>"

    bot.send_message(
        message.chat.id,
        text,
        reply_markup=plans_main_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# ADD PLAN - START
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_admin_add")
def plan_admin_add(call):

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    if not is_admin(call.from_user.id):
        bot.send_message(
            call.message.chat.id,
            "⛔️ دسترسی رد شد: is_admin() برای user_id "
            f"<code>{call.from_user.id}</code> مقدار False برگردوند."
        )
        return

    try:
        user_id = call.from_user.id

        clear_state(user_id)

        PLAN_CREATION[user_id] = {
            "step": "name",
            "data": {}
        }

        bot.send_message(
            call.message.chat.id,
            "➕ <b>افزودن پلن جدید</b>\n\n"
            "🏷 نام پلن را وارد کنید:\n\n"
            "مثال:\n"
            "<code>آلمان ویژه 100GB</code>",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    except Exception:
        err = traceback.format_exc()
        bot.send_message(
            call.message.chat.id,
            "❌ خطا در شروع افزودن پلن:\n\n"
            f"<code>{err[-3500:]}</code>",
            parse_mode="HTML"
        )


# ============================================================
# ADD PLAN - TEXT INPUT
# ============================================================

@bot.message_handler(
    func=lambda message:
        message.from_user.id in PLAN_CREATION
        and PLAN_CREATION[message.from_user.id]["step"] is not None
)
def plan_creation_handler(message):

    user_id = message.from_user.id

    if not is_admin(user_id):
        return

    state = PLAN_CREATION.get(user_id)

    if not state:
        return

    step = state["step"]
    value = (message.text or "").strip()
    editing = is_editing(state)

    # --------------------------------------------------------
    # NAME
    # --------------------------------------------------------

    if step == "name":

        if not value:
            bot.send_message(
                message.chat.id,
                "❌ نام پلن نمی‌تواند خالی باشد.\n\n"
                "🏷 دوباره نام پلن را وارد کنید:",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["name"] = value

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "description"

        bot.send_message(
            message.chat.id,
            "📝 توضیحات پلن را وارد کنید:\n\n"
            "اگر توضیحی نمی‌خواهید، عبارت <code>ندارد</code> را بفرستید.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # DESCRIPTION
    # --------------------------------------------------------

    elif step == "description":

        if value == "ندارد":
            value = ""

        state["data"]["description"] = value

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "panel"

        show_panel_selection(message.chat.id)

    # --------------------------------------------------------
    # VOLUME
    # --------------------------------------------------------

    elif step == "volume":

        try:
            volume = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ حجم باید عدد باشد.\n\n"
                "مثال: <code>100</code>",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            return

        if volume <= 0:
            bot.send_message(
                message.chat.id,
                "❌ حجم باید بیشتر از صفر باشد.",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["volume"] = volume

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "duration"

        bot.send_message(
            message.chat.id,
            "⏳ مدت اعتبار پلن را به روز وارد کنید:\n\n"
            "مثال: <code>30</code>",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # DURATION
    # --------------------------------------------------------

    elif step == "duration":

        try:
            duration = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ مدت باید عدد باشد.\n\n"
                "مثال: <code>30</code>",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            return

        if duration <= 0:
            bot.send_message(
                message.chat.id,
                "❌ مدت باید بیشتر از صفر باشد.",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["duration"] = duration

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "devices"

        bot.send_message(
            message.chat.id,
            "📱 تعداد دستگاه / کاربر را وارد کنید:\n\n"
            "مثال: <code>2</code>",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # DEVICES
    # --------------------------------------------------------

    elif step == "devices":

        try:
            devices = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ تعداد دستگاه باید عدد باشد.\n\n"
                "مثال: <code>2</code>",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            return

        if devices <= 0:
            bot.send_message(
                message.chat.id,
                "❌ تعداد دستگاه باید بیشتر از صفر باشد.",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["devices"] = devices

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "price"

        bot.send_message(
            message.chat.id,
            "💰 قیمت فروش پلن را به تومان وارد کنید:\n\n"
            "مثال: <code>250000</code>",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # PRICE
    # --------------------------------------------------------

    elif step == "price":

        try:
            price = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ قیمت باید عدد باشد.\n\n"
                "مثال: <code>250000</code>",
                reply_markup=back_keyboard(),
                parse_mode="HTML"
            )
            return

        if price <= 0:
            bot.send_message(
                message.chat.id,
                "❌ قیمت باید بیشتر از صفر باشد.",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["price"] = price

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "reseller_price"

        bot.send_message(
            message.chat.id,
            "🤝 قیمت نماینده را به تومان وارد کنید:\n\n"
            "مثال: <code>220000</code>\n\n"
            "اگر قیمت نماینده ندارید، <code>0</code> وارد کنید.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # RESELLER PRICE
    # --------------------------------------------------------

    elif step == "reseller_price":

        try:
            reseller_price = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ قیمت نماینده باید عدد باشد.",
                reply_markup=back_keyboard()
            )
            return

        if reseller_price < 0:
            bot.send_message(
                message.chat.id,
                "❌ قیمت نماینده نمی‌تواند منفی باشد.",
                reply_markup=back_keyboard()
            )
            return

        state["data"]["reseller_price"] = reseller_price

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "location"

        bot.send_message(
            message.chat.id,
            "📍 لوکیشن پلن را وارد کنید:\n\n"
            "مثال: <code>Germany</code>\n\n"
            "اگر نمی‌خواهید ثبت شود، <code>ندارد</code> بفرستید.",
            reply_markup=back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # LOCATION
    # --------------------------------------------------------

    elif step == "location":

        if value == "ندارد":
            value = ""

        state["data"]["location"] = value

        if editing:
            state["step"] = "edit_menu"
            show_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "preview"

        send_plan_preview(message.chat.id, user_id)


# ============================================================
# PANEL SELECTION
# ============================================================

def show_panel_selection(chat_id):

    panels = db_execute(
        """
        SELECT *
        FROM panels
        WHERE active=1
        ORDER BY id ASC
        """,
        fetchall=True
    )

    kb = types.InlineKeyboardMarkup()

    if not panels:
        kb.add(
            types.InlineKeyboardButton(
                "🔄 تلاش مجدد",
                callback_data="plan_admin_panel_refresh"
            )
        )

        kb.add(
            types.InlineKeyboardButton(
                "🔙 بازگشت",
                callback_data="plan_admin_back"
            )
        )

        bot.send_message(
            chat_id,
            "🖥 <b>انتخاب پنل</b>\n\n"
            "❌ هیچ پنل فعالی در دیتابیس وجود ندارد.\n\n"
            "ابتدا یک پنل PasarGuard اضافه و فعال کنید.",
            reply_markup=kb,
            parse_mode="HTML"
        )
        return

    for panel in panels:

        status = "🟢"

        kb.add(
            types.InlineKeyboardButton(
                f"{status} {panel['name']}",
                callback_data=f"plan_panel:{panel['id']}"
            )
        )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_back"
        )
    )

    bot.send_message(
        chat_id,
        "🖥 <b>پنل PasarGuard را انتخاب کنید:</b>\n\n"
        "این پلن بعداً برای ساخت سرویس از همین پنل استفاده خواهد کرد.",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "plan_admin_panel_refresh")
def plan_panel_refresh(call):

    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    show_panel_selection(call.message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_panel:"))
def plan_panel_selected(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id

    state = PLAN_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(
            call.id,
            "❌ فرآیند افزودن پلن منقضی شده است."
        )
        return

    panel_id = int(call.data.split(":")[1])

    panel = db_execute(
        "SELECT * FROM panels WHERE id=? AND active=1",
        (panel_id,),
        fetchone=True
    )

    if not panel:
        bot.answer_callback_query(
            call.id,
            "❌ این پنل دیگر فعال نیست."
        )
        return

    state["data"]["panel_id"] = panel_id
    state["data"]["panel_name"] = panel["name"]

    bot.answer_callback_query(call.id)

    if is_editing(state):
        state["step"] = "edit_menu"
        show_edit_menu(call.message.chat.id, user_id)
        return

    state["step"] = "volume"

    bot.send_message(
        call.message.chat.id,
        f"🖥 پنل انتخاب شد: <b>{panel['name']}</b>\n\n"
        "📦 حجم پلن را به GB وارد کنید:\n\n"
        "مثال: <code>100</code>",
        reply_markup=back_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# PLAN PREVIEW
# ============================================================

def send_plan_preview(chat_id, user_id):

    state = PLAN_CREATION.get(user_id)

    if not state:
        return

    data = state["data"]

    description = data.get("description") or "ندارد"
    location = data.get("location") or "ندارد"
    reseller_price = data.get("reseller_price", 0)

    text = (
        "👀 <b>پیش‌نمایش پلن</b>\n"
        "━━━━━━━━━━━━━━\n\n"
        f"🏷 نام: <b>{data.get('name')}</b>\n\n"
        f"📝 توضیحات:\n{description}\n\n"
        f"🖥 پنل: <b>{data.get('panel_name', '---')}</b>\n"
        f"📦 حجم: <b>{data.get('volume')} GB</b>\n"
        f"⏳ مدت: <b>{data.get('duration')} روز</b>\n"
        f"📱 دستگاه: <b>{data.get('devices')}</b>\n"
        f"💰 قیمت: <b>{data.get('price'):,} تومان</b>\n"
        f"🤝 قیمت نماینده: <b>{reseller_price:,} تومان</b>\n"
        f"📍 لوکیشن: <b>{location}</b>\n\n"
        "━━━━━━━━━━━━━━\n"
        "آیا اطلاعات صحیح است؟"
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "✅ ساخت پلن",
            callback_data="plan_create_confirm"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "✏️ اصلاح",
            callback_data="plan_edit_start"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_back"
        )
    )

    bot.send_message(
        chat_id,
        text,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# CREATE PLAN
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_create_confirm")
def plan_create_confirm(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = PLAN_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(
            call.id,
            "❌ اطلاعات ساخت پلن پیدا نشد."
        )
        return

    data = state["data"]

    max_order_row = db_execute(
        "SELECT COALESCE(MAX(sort_order), -1) AS max_order FROM plans",
        fetchone=True
    )
    next_order = (max_order_row["max_order"] if max_order_row else -1) + 1

    try:
        db_execute(
            """
            INSERT INTO plans
            (
                name,
                description,
                price,
                volume,
                duration,
                devices,
                reseller_price,
                location,
                panel_id,
                active,
                sort_order,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                data["name"],
                data.get("description", ""),
                data["price"],
                data["volume"],
                data["duration"],
                data["devices"],
                data.get("reseller_price", 0),
                data.get("location", ""),
                data["panel_id"],
                next_order,
                now()
            )
        )

    except Exception as e:

        bot.answer_callback_query(
            call.id,
            "❌ خطا در ساخت پلن"
        )

        bot.send_message(
            call.message.chat.id,
            "❌ <b>ساخت پلن انجام نشد.</b>\n\n"
            f"<code>{str(e)}</code>",
            parse_mode="HTML",
            reply_markup=back_keyboard()
        )

        return

    clear_state(user_id)

    bot.answer_callback_query(
        call.id,
        "✅ پلن ساخته شد"
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "💎 مدیریت پلن‌ها",
            callback_data="plan_admin_home"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="admin_main"
        )
    )

    bot.send_message(
        call.message.chat.id,
        "✅ <b>پلن با موفقیت ساخته شد.</b>\n\n"
        f"💎 {data['name']}",
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# EDIT START
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_edit_start")
def plan_edit_start(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = PLAN_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(
            call.id,
            "❌ اطلاعات پلن پیدا نشد."
        )
        return

    state["step"] = "edit_menu"

    bot.answer_callback_query(call.id)

    show_edit_menu(
        call.message.chat.id,
        user_id
    )


def show_edit_menu(chat_id, user_id):

    kb = types.InlineKeyboardMarkup()

    fields = [
        ("🏷 نام", "name"),
        ("📝 توضیحات", "description"),
        ("🖥 پنل", "panel"),
        ("📦 حجم", "volume"),
        ("⏳ مدت", "duration"),
        ("📱 دستگاه", "devices"),
        ("💰 قیمت", "price"),
        ("🤝 قیمت نماینده", "reseller_price"),
        ("📍 لوکیشن", "location"),
    ]

    for title, field in fields:
        kb.add(
            types.InlineKeyboardButton(
                title,
                callback_data=f"plan_edit_field:{field}"
            )
        )

    kb.add(
        types.InlineKeyboardButton(
            "👀 پیش‌نمایش",
            callback_data="plan_edit_preview"
        )
    )

    state = PLAN_CREATION.get(user_id, {})
    if is_editing(state):
        kb.add(
            types.InlineKeyboardButton(
                "💾 ذخیره تغییرات",
                callback_data="plan_save_edit"
            )
        )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_back"
        )
    )

    bot.send_message(
        chat_id,
        "✏️ <b>کدام قسمت را می‌خواهید اصلاح کنید؟</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_edit_field:"))
def plan_edit_field(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = PLAN_CREATION.get(user_id)

    if not state:
        return

    field = call.data.split(":")[1]

    if field == "panel":
        state["step"] = "panel"
        bot.answer_callback_query(call.id)
        show_panel_selection(call.message.chat.id)
        return

    state["step"] = field

    prompts = {
        "name": "🏷 نام جدید پلن را وارد کنید:",
        "description": "📝 توضیحات جدید را وارد کنید:",
        "volume": "📦 حجم جدید را به GB وارد کنید:",
        "duration": "⏳ مدت جدید را به روز وارد کنید:",
        "devices": "📱 تعداد دستگاه جدید را وارد کنید:",
        "price": "💰 قیمت جدید را به تومان وارد کنید:",
        "reseller_price": "🤝 قیمت نماینده جدید را وارد کنید:",
        "location": "📍 لوکیشن جدید را وارد کنید:",
    }

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        prompts.get(field, "مقدار جدید را وارد کنید:"),
        reply_markup=back_keyboard("plan_edit_back"),
        parse_mode="HTML"
    )


# ============================================================
# EDIT PREVIEW
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_edit_preview")
def plan_edit_preview(call):

    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    send_plan_preview(
        call.message.chat.id,
        call.from_user.id
    )


# ============================================================
# PLAN LIST (+ تنظیم مستقیم جایگاه با عدد)
# ============================================================

def _plan_list_keyboard(plans):
    """
    برای هر پلن، شماره‌ی جایگاه فعلی‌اش (۱، ۲، ۳...) کنار نامش
    نشان داده می‌شود، به‌همراه یک دکمه «🔢 تنظیم جایگاه» که با زدنش
    می‌توان مستقیماً عدد جایگاه دلخواه را وارد کرد (مثلاً «۲» یعنی
    این پلن باید دومین پلن نمایش داده‌شده باشد). این کار فقط
    sort_order را عوض می‌کند و به سرویس‌های متصل به این پلن هیچ
    آسیبی نمی‌رساند.
    """
    kb = types.InlineKeyboardMarkup()

    for index, plan in enumerate(plans, start=1):
        status = "🟢" if plan["active"] else "🔴"

        kb.row(
            types.InlineKeyboardButton(
                f"{index}. {status} {plan['name']}",
                callback_data=f"planadmin:{plan['id']}"
            ),
            types.InlineKeyboardButton(
                "🔢 تنظیم جایگاه",
                callback_data=f"plan_set_order:{plan['id']}"
            )
        )

    return kb


def _render_plan_list(chat_id, message_id=None):
    plans = db_execute(
        """
        SELECT *
        FROM plans
        ORDER BY sort_order ASC, id ASC
        """,
        fetchall=True
    )

    if not plans:
        kb = types.InlineKeyboardMarkup()
        kb.add(
            types.InlineKeyboardButton(
                "➕ افزودن پلن",
                callback_data="plan_admin_add"
            )
        )
        kb.add(
            types.InlineKeyboardButton(
                "🔙 بازگشت",
                callback_data="plan_admin_home"
            )
        )
        text = "📋 <b>لیست پلن‌های VPN</b>\n\n❌ هنوز هیچ پلنی ساخته نشده."
    else:
        kb = _plan_list_keyboard(plans)
        kb.add(
            types.InlineKeyboardButton(
                "🔙 بازگشت",
                callback_data="plan_admin_home"
            )
        )
        text = (
            "📋 <b>لیست پلن‌های VPN</b>\n\n"
            "برای تغییر ترتیب نمایش، روی «🔢 تنظیم جایگاه» کنار هر پلن بزنید "
            "و عدد جایگاه دلخواه (مثلاً 1 برای اول شدن) را ارسال کنید."
        )

    if message_id:
        try:
            bot.edit_message_text(
                text,
                chat_id,
                message_id,
                reply_markup=kb,
                parse_mode="HTML"
            )
            return
        except Exception:
            pass

    bot.send_message(
        chat_id,
        text,
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "plan_admin_list")
def plan_admin_list(call):

    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    _render_plan_list(call.message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_set_order:"))
def plan_set_order_start(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute("SELECT name FROM plans WHERE id=?", (plan_id,), fetchone=True)
    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن پیدا نشد.", show_alert=True)
        return

    total = db_execute("SELECT COUNT(*) AS c FROM plans", fetchone=True)["c"]

    bot.answer_callback_query(call.id)

    msg = bot.send_message(
        call.message.chat.id,
        f"🔢 <b>تنظیم جایگاه پلن «{plan['name']}»</b>\n\n"
        f"در حال حاضر {total} پلن وجود دارد.\n"
        f"عددی بین 1 تا {total} بفرستید تا این پلن دقیقاً در همان جایگاه قرار بگیرد.\n\n"
        "مثال: اگر می‌خواهید این پلن اول لیست باشد، عدد <code>1</code> را بفرستید.",
        parse_mode="HTML"
    )
    bot.register_next_step_handler(msg, plan_set_order_save, plan_id)


def plan_set_order_save(message, plan_id):

    if not is_admin(message.from_user.id):
        return

    text = (message.text or "").strip()

    if not text.isdigit():
        msg = bot.send_message(
            message.chat.id,
            "❌ لطفاً فقط یک عدد صحیح ارسال کنید (مثال: 1):"
        )
        bot.register_next_step_handler(msg, plan_set_order_save, plan_id)
        return

    target_position = int(text)

    plans = db_execute(
        "SELECT id FROM plans ORDER BY sort_order ASC, id ASC",
        fetchall=True
    )
    plan_ids = [p["id"] for p in plans]

    if plan_id not in plan_ids:
        bot.send_message(message.chat.id, "❌ این پلن دیگر وجود ندارد.")
        return

    total = len(plan_ids)
    target_position = max(1, min(target_position, total))

    # پلن مورد نظر را از جای فعلی‌اش بردار و در جایگاه هدف (0-based) بگذار
    plan_ids.remove(plan_id)
    plan_ids.insert(target_position - 1, plan_id)

    # حالا کل لیست را دوباره با sort_order پیوسته (0, 1, 2, ...) ذخیره کن
    for order, pid in enumerate(plan_ids):
        db_execute("UPDATE plans SET sort_order=? WHERE id=?", (order, pid))

    bot.send_message(
        message.chat.id,
        f"✅ جایگاه پلن به {target_position} تغییر کرد."
    )

    _render_plan_list(message.chat.id)


# ============================================================
# PLAN DETAILS
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("planadmin:"))
def plan_admin_details(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute(
        """
        SELECT
            plans.*,
            panels.name AS panel_name
        FROM plans
        LEFT JOIN panels
            ON panels.id = plans.panel_id
        WHERE plans.id=?
        """,
        (plan_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(
            call.id,
            "❌ پلن پیدا نشد."
        )
        return

    description = plan["description"] or "ندارد"
    location = plan["location"] or "ندارد"
    panel_name = plan["panel_name"] or "بدون پنل"

    status = "🟢 فعال" if plan["active"] else "🔴 غیرفعال"

    text = (
        f"💎 <b>{plan['name']}</b>\n"
        "━━━━━━━━━━━━━━\n\n"
        f"📝 توضیحات:\n{description}\n\n"
        f"💰 قیمت: <b>{plan['price']:,} تومان</b>\n"
        f"📊 حجم: <b>{plan['volume']} GB</b>\n"
        f"⏳ مدت: <b>{plan['duration']} روز</b>\n"
        f"📱 دستگاه: <b>{plan['devices']}</b>\n"
        f"🤝 قیمت نماینده: <b>{plan['reseller_price']:,} تومان</b>\n"
        f"📍 لوکیشن: <b>{location}</b>\n"
        f"🖥 پنل: <b>{panel_name}</b>\n"
        f"📌 وضعیت: <b>{status}</b>\n\n"
        "━━━━━━━━━━━━━━"
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "✏️ ویرایش",
            callback_data=f"plan_edit:{plan_id}"
        )
    )

    if plan["active"]:
        kb.add(
            types.InlineKeyboardButton(
                "🔴 غیرفعال کردن",
                callback_data=f"plan_toggle:{plan_id}"
            )
        )
    else:
        kb.add(
            types.InlineKeyboardButton(
                "🟢 فعال کردن",
                callback_data=f"plan_toggle:{plan_id}"
            )
        )

    kb.add(
        types.InlineKeyboardButton(
            "🗑 حذف",
            callback_data=f"plan_delete:{plan_id}"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_list"
        )
    )

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        text,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# TOGGLE PLAN
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_toggle:"))
def plan_toggle(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT active FROM plans WHERE id=?",
        (plan_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(
            call.id,
            "❌ پلن پیدا نشد."
        )
        return

    new_status = 0 if plan["active"] else 1

    db_execute(
        "UPDATE plans SET active=? WHERE id=?",
        (new_status, plan_id)
    )

    bot.answer_callback_query(
        call.id,
        "✅ وضعیت پلن تغییر کرد."
    )

    fake_call = call
    fake_call.data = f"planadmin:{plan_id}"
    plan_admin_details(fake_call)


# ============================================================
# DELETE PLAN
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_delete:"))
def plan_delete(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT name FROM plans WHERE id=?",
        (plan_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(
            call.id,
            "❌ پلن پیدا نشد."
        )
        return

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "⚠️ بله، حذف شود",
            callback_data=f"plan_delete_confirm:{plan_id}"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 انصراف",
            callback_data=f"planadmin:{plan_id}"
        )
    )

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        f"⚠️ <b>حذف پلن</b>\n\n"
        f"💎 {plan['name']}\n\n"
        "آیا مطمئن هستید؟",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_delete_confirm:"))
def plan_delete_confirm(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT name FROM plans WHERE id=?",
        (plan_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(
            call.id,
            "❌ پلن پیدا نشد."
        )
        return

    services = db_execute(
        "SELECT COUNT(*) AS count FROM services WHERE plan_id=?",
        (plan_id,),
        fetchone=True
    )

    if services and services["count"] > 0:

        bot.answer_callback_query(
            call.id,
            "⚠️ این پلن سرویس دارد و حذف نشد."
        )

        bot.send_message(
            call.message.chat.id,
            "⚠️ <b>این پلن قابل حذف نیست.</b>\n\n"
            f"💎 {plan['name']}\n"
            f"📦 تعداد سرویس‌های ساخته‌شده: "
            f"<b>{services['count']}</b>\n\n"
            "برای جلوگیری از خراب شدن سابقه سرویس‌ها، "
            "پلن را به‌جای حذف، غیرفعال کنید.",
            reply_markup=back_keyboard("plan_admin_list"),
            parse_mode="HTML"
        )

        return

    db_execute(
        "DELETE FROM plans WHERE id=?",
        (plan_id,)
    )

    bot.answer_callback_query(
        call.id,
        "✅ پلن حذف شد."
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "📋 لیست پلن‌ها",
            callback_data="plan_admin_list"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_home"
        )
    )

    bot.send_message(
        call.message.chat.id,
        "✅ پلن با موفقیت حذف شد.",
        reply_markup=kb
    )


# ============================================================
# EDIT EXISTING PLAN
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("plan_edit:"))
def plan_edit_existing(call):

    if not is_admin(call.from_user.id):
        return

    plan_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT * FROM plans WHERE id=?",
        (plan_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(
            call.id,
            "❌ پلن پیدا نشد."
        )
        return

    user_id = call.from_user.id

    PLAN_CREATION[user_id] = {
        "step": "edit_menu",
        "data": {
            "editing_plan_id": plan_id,
            "name": plan["name"],
            "description": plan["description"] or "",
            "price": plan["price"],
            "volume": plan["volume"],
            "duration": plan["duration"],
            "devices": plan["devices"],
            "reseller_price": plan["reseller_price"],
            "location": plan["location"] or "",
            "panel_id": plan["panel_id"],
        }
    }

    if plan["panel_id"]:

        panel = db_execute(
            "SELECT name FROM panels WHERE id=?",
            (plan["panel_id"],),
            fetchone=True
        )

        if panel:
            PLAN_CREATION[user_id]["data"]["panel_name"] = panel["name"]

    bot.answer_callback_query(call.id)

    show_edit_menu(
        call.message.chat.id,
        user_id
    )


# ============================================================
# SAVE EDITED PLAN
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_save_edit")
def plan_save_edit(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = PLAN_CREATION.get(user_id)

    if not state:
        return

    data = state["data"]
    plan_id = data.get("editing_plan_id")

    if not plan_id:
        return

    db_execute(
        """
        UPDATE plans
        SET
            name=?,
            description=?,
            price=?,
            volume=?,
            duration=?,
            devices=?,
            reseller_price=?,
            location=?,
            panel_id=?
        WHERE id=?
        """,
        (
            data["name"],
            data.get("description", ""),
            data["price"],
            data["volume"],
            data["duration"],
            data["devices"],
            data.get("reseller_price", 0),
            data.get("location", ""),
            data.get("panel_id"),
            plan_id
        )
    )

    clear_state(user_id)

    bot.answer_callback_query(
        call.id,
        "✅ پلن ویرایش شد."
    )

    fake_call = call
    fake_call.data = f"planadmin:{plan_id}"
    plan_admin_details(fake_call)


# ============================================================
# EDIT BACK
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_edit_back")
def plan_edit_back(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = PLAN_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(call.id)
        return

    state["step"] = "edit_menu"

    bot.answer_callback_query(call.id)

    show_edit_menu(
        call.message.chat.id,
        user_id
    )


# ============================================================
# GENERAL BACK
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_admin_back")
def plan_admin_back(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id

    state = PLAN_CREATION.get(user_id)

    if state and state.get("step"):

        step = state["step"]

        previous_steps = {
            "description": "name",
            "panel": "description",
            "volume": "panel",
            "duration": "volume",
            "devices": "duration",
            "price": "devices",
            "reseller_price": "price",
            "location": "reseller_price",
            "preview": "location",
        }

        previous = previous_steps.get(step)

        if previous:
            state["step"] = previous

            bot.answer_callback_query(call.id)

            if previous == "name":
                bot.send_message(
                    call.message.chat.id,
                    "🏷 نام پلن را وارد کنید:",
                    reply_markup=back_keyboard(),
                )

            elif previous == "description":
                bot.send_message(
                    call.message.chat.id,
                    "📝 توضیحات پلن را وارد کنید:",
                    reply_markup=back_keyboard(),
                )

            elif previous == "panel":
                show_panel_selection(call.message.chat.id)

            elif previous == "volume":
                bot.send_message(
                    call.message.chat.id,
                    "📦 حجم پلن را به GB وارد کنید:",
                    reply_markup=back_keyboard()
                )

            elif previous == "duration":
                bot.send_message(
                    call.message.chat.id,
                    "⏳ مدت اعتبار را به روز وارد کنید:",
                    reply_markup=back_keyboard()
                )

            elif previous == "devices":
                bot.send_message(
                    call.message.chat.id,
                    "📱 تعداد دستگاه را وارد کنید:",
                    reply_markup=back_keyboard()
                )

            elif previous == "price":
                bot.send_message(
                    call.message.chat.id,
                    "💰 قیمت پلن را به تومان وارد کنید:",
                    reply_markup=back_keyboard()
                )

            elif previous == "reseller_price":
                bot.send_message(
                    call.message.chat.id,
                    "🤝 قیمت نماینده را وارد کنید:",
                    reply_markup=back_keyboard()
                )

            elif previous == "location":
                bot.send_message(
                    call.message.chat.id,
                    "📍 لوکیشن پلن را وارد کنید:",
                    reply_markup=back_keyboard()
                )

            return

    clear_state(user_id)

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        "💎 <b>مدیریت پلن‌های VPN</b>",
        reply_markup=plans_main_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# PLAN ADMIN HOME
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "plan_admin_home")
def plan_admin_home(call):

    if not is_admin(call.from_user.id):
        return

    clear_state(call.from_user.id)

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        "💎 <b>مدیریت پلن‌های VPN</b>",
        reply_markup=plans_main_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# ============================================================
# VOLUME-INCREASE PLANS — مدیریت مستقل پلن‌های افزایش حجم
# همون ساختار بالا، فقط روی جدول renewal_plans
# ============================================================
# ============================================================

RENEWAL_CREATION = {}


def get_renewal_state(user_id):
    if user_id not in RENEWAL_CREATION:
        RENEWAL_CREATION[user_id] = {
            "step": None,
            "data": {}
        }
    return RENEWAL_CREATION[user_id]


def clear_renewal_state(user_id):
    RENEWAL_CREATION.pop(user_id, None)


def is_editing_renewal(state):
    return bool(state.get("data", {}).get("editing_renewal_id"))


def renewal_back_keyboard(callback_data="renewal_admin_back"):
    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data=callback_data
        )
    )
    return kb


def renewal_main_keyboard():
    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "➕ افزودن پلن افزایش حجم",
            callback_data="renewal_admin_add"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "📋 لیست پلن‌های افزایش حجم",
            callback_data="renewal_admin_list"
        )
    )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="plan_admin_home"
        )
    )

    return kb


# ============================================================
# VOLUME-INCREASE — HOME
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_admin_home")
def renewal_admin_home(call):

    if not is_admin(call.from_user.id):
        return

    clear_renewal_state(call.from_user.id)

    plans = db_execute(
        "SELECT * FROM renewal_plans ORDER BY sort_order ASC, id ASC",
        fetchall=True
    )

    text = "⚡️ <b>مدیریت پلن‌های افزایش حجم</b>\n\n"

    if not plans:
        text += "❌ هنوز هیچ پلن افزایش حجمی ساخته نشده است."
    else:
        text += f"📦 تعداد پلن‌های افزایش حجم: <b>{len(plans)}</b>"

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        text,
        reply_markup=renewal_main_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — ADD START
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_admin_add")
def renewal_admin_add(call):

    try:
        bot.answer_callback_query(call.id)
    except Exception:
        pass

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id

    clear_renewal_state(user_id)

    RENEWAL_CREATION[user_id] = {
        "step": "name",
        "data": {}
    }

    bot.send_message(
        call.message.chat.id,
        "⚡️ <b>افزودن پلن افزایش حجم جدید</b>\n\n"
        "🏷 نام پلن افزایش حجم را وارد کنید:\n\n"
        "مثال:\n"
        "<code>افزایش حجم 50GB</code>",
        reply_markup=renewal_back_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — TEXT INPUT (WIZARD)
# ============================================================

@bot.message_handler(
    func=lambda message:
        message.from_user.id in RENEWAL_CREATION
        and RENEWAL_CREATION[message.from_user.id]["step"] is not None
)
def renewal_creation_handler(message):

    user_id = message.from_user.id

    if not is_admin(user_id):
        return

    state = RENEWAL_CREATION.get(user_id)

    if not state:
        return

    step = state["step"]
    value = (message.text or "").strip()
    editing = is_editing_renewal(state)

    # --------------------------------------------------------
    # NAME
    # --------------------------------------------------------

    if step == "name":

        if not value:
            bot.send_message(
                message.chat.id,
                "❌ نام پلن نمی‌تواند خالی باشد.\n\n"
                "🏷 دوباره نام پلن افزایش حجم را وارد کنید:",
                reply_markup=renewal_back_keyboard()
            )
            return

        state["data"]["name"] = value

        if editing:
            state["step"] = "edit_menu"
            show_renewal_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "description"

        bot.send_message(
            message.chat.id,
            "📝 توضیحات پلن افزایش حجم را وارد کنید:\n\n"
            "اگر نمی‌خواهید، عبارت <code>ندارد</code> را بفرستید.",
            reply_markup=renewal_back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # DESCRIPTION
    # --------------------------------------------------------

    elif step == "description":

        if value == "ندارد":
            value = ""

        state["data"]["description"] = value

        if editing:
            state["step"] = "edit_menu"
            show_renewal_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "panel"

        show_renewal_panel_selection(message.chat.id)

    # --------------------------------------------------------
    # DURATION
    # --------------------------------------------------------

    elif step == "duration":

        try:
            duration = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ مدت باید عدد باشد.\n\n"
                "مثال: <code>30</code>",
                reply_markup=renewal_back_keyboard(),
                parse_mode="HTML"
            )
            return

        if duration <= 0:
            bot.send_message(
                message.chat.id,
                "❌ مدت باید بیشتر از صفر باشد.",
                reply_markup=renewal_back_keyboard()
            )
            return

        state["data"]["duration"] = duration

        if editing:
            state["step"] = "edit_menu"
            show_renewal_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "volume"

        bot.send_message(
            message.chat.id,
            "📦 مقدار حجمی که با این پلن اضافه می‌شود را به GB وارد کنید:\n\n"
            "(این عدد به حجم فعلی سرویس اضافه می‌شود، نه جایگزین آن)\n\n"
            "مثال: <code>50</code>",
            reply_markup=renewal_back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # VOLUME
    # --------------------------------------------------------

    elif step == "volume":

        try:
            volume = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ حجم باید عدد باشد.\n\n"
                "مثال: <code>50</code>",
                reply_markup=renewal_back_keyboard(),
                parse_mode="HTML"
            )
            return

        if volume <= 0:
            bot.send_message(
                message.chat.id,
                "❌ حجم باید بیشتر از صفر باشد.",
                reply_markup=renewal_back_keyboard()
            )
            return

        state["data"]["volume"] = volume

        if editing:
            state["step"] = "edit_menu"
            show_renewal_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "price"

        bot.send_message(
            message.chat.id,
            "💰 قیمت این پلن افزایش حجم را به تومان وارد کنید:\n\n"
            "مثال: <code>180000</code>",
            reply_markup=renewal_back_keyboard(),
            parse_mode="HTML"
        )

    # --------------------------------------------------------
    # PRICE
    # --------------------------------------------------------

    elif step == "price":

        try:
            price = int(value)
        except ValueError:
            bot.send_message(
                message.chat.id,
                "❌ قیمت باید عدد باشد.\n\n"
                "مثال: <code>180000</code>",
                reply_markup=renewal_back_keyboard(),
                parse_mode="HTML"
            )
            return

        if price <= 0:
            bot.send_message(
                message.chat.id,
                "❌ قیمت باید بیشتر از صفر باشد.",
                reply_markup=renewal_back_keyboard()
            )
            return

        state["data"]["price"] = price

        if editing:
            state["step"] = "edit_menu"
            show_renewal_edit_menu(message.chat.id, user_id)
            return

        state["step"] = "preview"

        send_renewal_preview(message.chat.id, user_id)


# ============================================================
# VOLUME-INCREASE — PANEL SELECTION
# ============================================================

def show_renewal_panel_selection(chat_id):

    panels = db_execute(
        "SELECT * FROM panels WHERE active=1 ORDER BY id ASC",
        fetchall=True
    )

    kb = types.InlineKeyboardMarkup()

    if not panels:
        kb.add(
            types.InlineKeyboardButton(
                "🔄 تلاش مجدد",
                callback_data="renewal_admin_panel_refresh"
            )
        )
        kb.add(
            types.InlineKeyboardButton(
                "🔙 بازگشت",
                callback_data="renewal_admin_back"
            )
        )
        bot.send_message(
            chat_id,
            "🖥 <b>انتخاب پنل</b>\n\n"
            "❌ هیچ پنل فعالی در دیتابیس وجود ندارد.\n\n"
            "ابتدا یک پنل PasarGuard اضافه و فعال کنید.",
            reply_markup=kb,
            parse_mode="HTML"
        )
        return

    for panel in panels:
        kb.add(
            types.InlineKeyboardButton(
                f"🟢 {panel['name']}",
                callback_data=f"renewal_panel:{panel['id']}"
            )
        )

    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="renewal_admin_back"
        )
    )

    bot.send_message(
        chat_id,
        "🖥 <b>پنل مرتبط با این پلن افزایش حجم را انتخاب کنید:</b>\n\n"
        "فقط برای سرویس‌های همین پنل قابل استفاده خواهد بود.",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "renewal_admin_panel_refresh")
def renewal_panel_refresh(call):

    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    show_renewal_panel_selection(call.message.chat.id)


@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_panel:"))
def renewal_panel_selected(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(
            call.id,
            "❌ فرآیند افزودن پلن افزایش حجم منقضی شده است."
        )
        return

    panel_id = int(call.data.split(":")[1])

    panel = db_execute(
        "SELECT * FROM panels WHERE id=? AND active=1",
        (panel_id,),
        fetchone=True
    )

    if not panel:
        bot.answer_callback_query(call.id, "❌ این پنل دیگر فعال نیست.")
        return

    state["data"]["panel_id"] = panel_id
    state["data"]["panel_name"] = panel["name"]

    bot.answer_callback_query(call.id)

    if is_editing_renewal(state):
        state["step"] = "edit_menu"
        show_renewal_edit_menu(call.message.chat.id, user_id)
        return

    state["step"] = "duration"

    bot.send_message(
        call.message.chat.id,
        f"🖥 پنل انتخاب شد: <b>{panel['name']}</b>\n\n"
        "⏳ مدت این پلن افزایش حجم را به روز وارد کنید:\n\n"
        "مثال: <code>15</code>",
        reply_markup=renewal_back_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — PREVIEW
# ============================================================

def send_renewal_preview(chat_id, user_id):

    state = RENEWAL_CREATION.get(user_id)

    if not state:
        return

    data = state["data"]
    description = data.get("description") or "ندارد"

    text = (
        "⚡️ <b>پیش‌نمایش پلن افزایش حجم</b>\n"
        "━━━━━━━━━━━━━━\n\n"
        f"🏷 نام: <b>{data.get('name')}</b>\n\n"
        f"📝 توضیحات:\n{description}\n\n"
        f"🖥 پنل: <b>{data.get('panel_name', '---')}</b>\n"
        f"⏳ مدت اضافه‌شونده: <b>{data.get('duration')} روز</b>\n"
        f"📦 حجم اضافه‌شونده: <b>{data.get('volume')} GB</b>\n"
        f"💰 قیمت: <b>{data.get('price'):,} تومان</b>\n\n"
        "━━━━━━━━━━━━━━\n"
        "آیا اطلاعات صحیح است؟"
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton(
            "✅ ساخت پلن افزایش حجم",
            callback_data="renewal_create_confirm"
        )
    )
    kb.add(
        types.InlineKeyboardButton(
            "✏️ اصلاح",
            callback_data="renewal_edit_start"
        )
    )
    kb.add(
        types.InlineKeyboardButton(
            "🔙 بازگشت",
            callback_data="renewal_admin_back"
        )
    )

    bot.send_message(
        chat_id,
        text,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — CREATE
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_create_confirm")
def renewal_create_confirm(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(call.id, "❌ اطلاعات ساخت پلن افزایش حجم پیدا نشد.")
        return

    data = state["data"]

    try:
        db_execute(
            """
            INSERT INTO renewal_plans
            (name, description, price, duration, volume, panel_id, active, sort_order, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (
                data["name"],
                data.get("description", ""),
                data["price"],
                data["duration"],
                data["volume"],
                data["panel_id"],
                now()
            )
        )
    except Exception as e:
        bot.answer_callback_query(call.id, "❌ خطا در ساخت پلن افزایش حجم")
        bot.send_message(
            call.message.chat.id,
            "❌ <b>ساخت پلن افزایش حجم انجام نشد.</b>\n\n"
            f"<code>{str(e)}</code>",
            parse_mode="HTML",
            reply_markup=renewal_back_keyboard()
        )
        return

    clear_renewal_state(user_id)

    bot.answer_callback_query(call.id, "✅ پلن افزایش حجم ساخته شد")

    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("⚡️ مدیریت پلن‌های افزایش حجم", callback_data="renewal_admin_home")
    )
    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="plan_admin_home")
    )

    bot.send_message(
        call.message.chat.id,
        "✅ <b>پلن افزایش حجم با موفقیت ساخته شد.</b>\n\n"
        f"⚡️ {data['name']}",
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — EDIT START / MENU
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_edit_start")
def renewal_edit_start(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(call.id, "❌ اطلاعات پلن افزایش حجم پیدا نشد.")
        return

    state["step"] = "edit_menu"

    bot.answer_callback_query(call.id)

    show_renewal_edit_menu(call.message.chat.id, user_id)


def show_renewal_edit_menu(chat_id, user_id):

    kb = types.InlineKeyboardMarkup()

    fields = [
        ("🏷 نام", "name"),
        ("📝 توضیحات", "description"),
        ("🖥 پنل", "panel"),
        ("⏳ مدت", "duration"),
        ("📦 حجم", "volume"),
        ("💰 قیمت", "price"),
    ]

    for title, field in fields:
        kb.add(
            types.InlineKeyboardButton(title, callback_data=f"renewal_edit_field:{field}")
        )

    kb.add(
        types.InlineKeyboardButton("👀 پیش‌نمایش", callback_data="renewal_edit_preview")
    )

    state = RENEWAL_CREATION.get(user_id, {})
    if is_editing_renewal(state):
        kb.add(
            types.InlineKeyboardButton("💾 ذخیره تغییرات", callback_data="renewal_save_edit")
        )

    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="renewal_admin_back")
    )

    bot.send_message(
        chat_id,
        "✏️ <b>کدام قسمت پلن افزایش حجم را می‌خواهید اصلاح کنید؟</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_edit_field:"))
def renewal_edit_field(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        return

    field = call.data.split(":")[1]

    if field == "panel":
        state["step"] = "panel"
        bot.answer_callback_query(call.id)
        show_renewal_panel_selection(call.message.chat.id)
        return

    state["step"] = field

    prompts = {
        "name": "🏷 نام جدید پلن افزایش حجم را وارد کنید:",
        "description": "📝 توضیحات جدید را وارد کنید:",
        "duration": "⏳ مدت جدید را به روز وارد کنید:",
        "volume": "📦 حجم اضافه‌شونده جدید را به GB وارد کنید:",
        "price": "💰 قیمت جدید را به تومان وارد کنید:",
    }

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        prompts.get(field, "مقدار جدید را وارد کنید:"),
        reply_markup=renewal_back_keyboard("renewal_edit_back"),
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data == "renewal_edit_preview")
def renewal_edit_preview(call):

    if not is_admin(call.from_user.id):
        return

    bot.answer_callback_query(call.id)

    send_renewal_preview(call.message.chat.id, call.from_user.id)


@bot.callback_query_handler(func=lambda call: call.data == "renewal_edit_back")
def renewal_edit_back(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        bot.answer_callback_query(call.id)
        return

    state["step"] = "edit_menu"

    bot.answer_callback_query(call.id)

    show_renewal_edit_menu(call.message.chat.id, user_id)


# ============================================================
# VOLUME-INCREASE — LIST
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_admin_list")
def renewal_admin_list(call):

    if not is_admin(call.from_user.id):
        return

    plans = db_execute(
        "SELECT * FROM renewal_plans ORDER BY sort_order ASC, id ASC",
        fetchall=True
    )

    kb = types.InlineKeyboardMarkup()

    if not plans:
        kb.add(
            types.InlineKeyboardButton("➕ افزودن پلن افزایش حجم", callback_data="renewal_admin_add")
        )
    else:
        for plan in plans:
            status = "🟢" if plan["active"] else "🔴"
            kb.add(
                types.InlineKeyboardButton(
                    f"{status} ⚡️ {plan['name']}",
                    callback_data=f"renewaladmin:{plan['id']}"
                )
            )

    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="renewal_admin_home")
    )

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        "📋 <b>لیست پلن‌های افزایش حجم</b>",
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — DETAILS
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewaladmin:"))
def renewal_admin_details(call):

    if not is_admin(call.from_user.id):
        return

    renewal_id = int(call.data.split(":")[1])

    plan = db_execute(
        """
        SELECT renewal_plans.*, panels.name AS panel_name
        FROM renewal_plans
        LEFT JOIN panels ON panels.id = renewal_plans.panel_id
        WHERE renewal_plans.id=?
        """,
        (renewal_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن افزایش حجم پیدا نشد.")
        return

    description = plan["description"] or "ندارد"
    panel_name = plan["panel_name"] or "بدون پنل"
    status = "🟢 فعال" if plan["active"] else "🔴 غیرفعال"

    text = (
        f"⚡️ <b>{plan['name']}</b>\n"
        "━━━━━━━━━━━━━━\n\n"
        f"📝 توضیحات:\n{description}\n\n"
        f"💰 قیمت: <b>{plan['price']:,} تومان</b>\n"
        f"⏳ مدت اضافه‌شونده: <b>{plan['duration']} روز</b>\n"
        f"📦 حجم اضافه‌شونده: <b>{plan['volume']} GB</b>\n"
        f"🖥 پنل: <b>{panel_name}</b>\n"
        f"📌 وضعیت: <b>{status}</b>\n\n"
        "━━━━━━━━━━━━━━"
    )

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton("✏️ ویرایش", callback_data=f"renewal_edit:{renewal_id}")
    )

    if plan["active"]:
        kb.add(
            types.InlineKeyboardButton("🔴 غیرفعال کردن", callback_data=f"renewal_toggle:{renewal_id}")
        )
    else:
        kb.add(
            types.InlineKeyboardButton("🟢 فعال کردن", callback_data=f"renewal_toggle:{renewal_id}")
        )

    kb.add(
        types.InlineKeyboardButton("🗑 حذف", callback_data=f"renewal_delete:{renewal_id}")
    )

    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="renewal_admin_list")
    )

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        text,
        reply_markup=kb,
        parse_mode="HTML"
    )


# ============================================================
# VOLUME-INCREASE — TOGGLE
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_toggle:"))
def renewal_toggle(call):

    if not is_admin(call.from_user.id):
        return

    renewal_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT active FROM renewal_plans WHERE id=?",
        (renewal_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن افزایش حجم پیدا نشد.")
        return

    new_status = 0 if plan["active"] else 1

    db_execute(
        "UPDATE renewal_plans SET active=? WHERE id=?",
        (new_status, renewal_id)
    )

    bot.answer_callback_query(call.id, "✅ وضعیت تغییر کرد.")

    fake_call = call
    fake_call.data = f"renewaladmin:{renewal_id}"
    renewal_admin_details(fake_call)


# ============================================================
# VOLUME-INCREASE — DELETE
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_delete:"))
def renewal_delete(call):

    if not is_admin(call.from_user.id):
        return

    renewal_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT name FROM renewal_plans WHERE id=?",
        (renewal_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن افزایش حجم پیدا نشد.")
        return

    kb = types.InlineKeyboardMarkup()

    kb.add(
        types.InlineKeyboardButton("⚠️ بله، حذف شود", callback_data=f"renewal_delete_confirm:{renewal_id}")
    )
    kb.add(
        types.InlineKeyboardButton("🔙 انصراف", callback_data=f"renewaladmin:{renewal_id}")
    )

    bot.answer_callback_query(call.id)

    bot.send_message(
        call.message.chat.id,
        f"⚠️ <b>حذف پلن افزایش حجم</b>\n\n"
        f"⚡️ {plan['name']}\n\n"
        "آیا مطمئن هستید؟",
        reply_markup=kb,
        parse_mode="HTML"
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_delete_confirm:"))
def renewal_delete_confirm(call):

    if not is_admin(call.from_user.id):
        return

    renewal_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT name FROM renewal_plans WHERE id=?",
        (renewal_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن افزایش حجم پیدا نشد.")
        return

    db_execute("DELETE FROM renewal_plans WHERE id=?", (renewal_id,))

    bot.answer_callback_query(call.id, "✅ پلن افزایش حجم حذف شد.")

    kb = types.InlineKeyboardMarkup()
    kb.add(
        types.InlineKeyboardButton("📋 لیست پلن‌های افزایش حجم", callback_data="renewal_admin_list")
    )
    kb.add(
        types.InlineKeyboardButton("🔙 بازگشت", callback_data="renewal_admin_home")
    )

    bot.send_message(
        call.message.chat.id,
        "✅ پلن افزایش حجم با موفقیت حذف شد.",
        reply_markup=kb
    )


# ============================================================
# VOLUME-INCREASE — EDIT EXISTING
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data.startswith("renewal_edit:"))
def renewal_edit_existing(call):

    if not is_admin(call.from_user.id):
        return

    renewal_id = int(call.data.split(":")[1])

    plan = db_execute(
        "SELECT * FROM renewal_plans WHERE id=?",
        (renewal_id,),
        fetchone=True
    )

    if not plan:
        bot.answer_callback_query(call.id, "❌ پلن افزایش حجم پیدا نشد.")
        return

    user_id = call.from_user.id

    RENEWAL_CREATION[user_id] = {
        "step": "edit_menu",
        "data": {
            "editing_renewal_id": renewal_id,
            "name": plan["name"],
            "description": plan["description"] or "",
            "price": plan["price"],
            "duration": plan["duration"],
            "volume": plan["volume"],
            "panel_id": plan["panel_id"],
        }
    }

    if plan["panel_id"]:
        panel = db_execute(
            "SELECT name FROM panels WHERE id=?",
            (plan["panel_id"],),
            fetchone=True
        )
        if panel:
            RENEWAL_CREATION[user_id]["data"]["panel_name"] = panel["name"]

    bot.answer_callback_query(call.id)

    show_renewal_edit_menu(call.message.chat.id, user_id)


# ============================================================
# VOLUME-INCREASE — SAVE EDIT
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_save_edit")
def renewal_save_edit(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if not state:
        return

    data = state["data"]
    renewal_id = data.get("editing_renewal_id")

    if not renewal_id:
        return

    db_execute(
        """
        UPDATE renewal_plans
        SET name=?, description=?, price=?, duration=?, volume=?, panel_id=?
        WHERE id=?
        """,
        (
            data["name"],
            data.get("description", ""),
            data["price"],
            data["duration"],
            data["volume"],
            data.get("panel_id"),
            renewal_id
        )
    )

    clear_renewal_state(user_id)

    bot.answer_callback_query(call.id, "✅ پلن افزایش حجم ویرایش شد.")

    fake_call = call
    fake_call.data = f"renewaladmin:{renewal_id}"
    renewal_admin_details(fake_call)


# ============================================================
# VOLUME-INCREASE — GENERAL BACK
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "renewal_admin_back")
def renewal_admin_back(call):

    if not is_admin(call.from_user.id):
        return

    user_id = call.from_user.id
    state = RENEWAL_CREATION.get(user_id)

    if state and state.get("step"):

        step = state["step"]

        previous_steps = {
            "description": "name",
            "panel": "description",
            "duration": "panel",
            "volume": "duration",
            "price": "volume",
            "preview": "price",
        }

        previous = previous_steps.get(step)

        if previous:
            state["step"] = previous

            bot.answer_callback_query(call.id)

            if previous == "name":
                bot.send_message(
                    call.message.chat.id,
                    "🏷 نام پلن افزایش حجم را وارد کنید:",
                    reply_markup=renewal_back_keyboard()
                )

            elif previous == "description":
                bot.send_message(
                    call.message.chat.id,
                    "📝 توضیحات پلن افزایش حجم را وارد کنید:",
                    reply_markup=renewal_back_keyboard()
                )

            elif previous == "panel":
                show_renewal_panel_selection(call.message.chat.id)

            elif previous == "duration":
                bot.send_message(
                    call.message.chat.id,
                    "⏳ مدت این پلن افزایش حجم را به روز وارد کنید:",
                    reply_markup=renewal_back_keyboard()
                )

            elif previous == "volume":
                bot.send_message(
                    call.message.chat.id,
                    "📦 حجم اضافه‌شونده را به GB وارد کنید:",
                    reply_markup=renewal_back_keyboard()
                )

            elif previous == "price":
                bot.send_message(
                    call.message.chat.id,
                    "💰 قیمت این پلن افزایش حجم را به تومان وارد کنید:",
                    reply_markup=renewal_back_keyboard()
                )

            return

    clear_renewal_state(user_id)

    bot.answer_callback_query(call.id)

    plans = db_execute(
        "SELECT * FROM renewal_plans ORDER BY sort_order ASC, id ASC",
        fetchall=True
    )

    text = "⚡️ <b>مدیریت پلن‌های افزایش حجم</b>\n\n"

    if not plans:
        text += "❌ هنوز هیچ پلن افزایش حجمی ساخته نشده است."
    else:
        text += f"📦 تعداد پلن‌های افزایش حجم: <b>{len(plans)}</b>"

    bot.send_message(
        call.message.chat.id,
        text,
        reply_markup=renewal_main_keyboard(),
        parse_mode="HTML"
    )


# ============================================================
# ADMIN MAIN — بازگشت به کیبورد اصلی پنل مدیریت
# ============================================================

@bot.callback_query_handler(func=lambda call: call.data == "admin_main")
def admin_main_callback(call):

    if not is_admin(call.from_user.id):
        return

    clear_state(call.from_user.id)

    bot.answer_callback_query(call.id)

    deleted = False
    try:
        bot.delete_message(
            call.message.chat.id,
            call.message.message_id
        )
        deleted = True
    except Exception:
        deleted = False

    if not deleted:
        try:
            bot.edit_message_text(
                "👑 پنل مدیریت",
                call.message.chat.id,
                call.message.message_id,
                reply_markup=None
            )
        except Exception:
            pass

    from core import admin_keyboard

    bot.send_message(
        call.message.chat.id,
        "👑 <b>پنل مدیریت VirangarVPN</b>",
        reply_markup=admin_keyboard(),
        parse_mode="HTML"
    )


# ==================== admin_reseller ====================
# ============================================================
# admin_reseller.py  [نسخه‌ی اصلاح‌شده]
# پنل سوپرادمین برای نمایندگی:
#   - مدیریت پلن‌های نمایندگی (نام، پنل مبدا، حجم، قیمت)
#   - لیست نماینده‌ها، استخر هر کدوم، و تنظیم دستی موجودی
#
# تغییرات این نسخه:
#   - هندلر انتخاب پنل (ares:pnpanel) اول به تلگرام جواب میده،
#     بعد کار دیتابیس رو انجام میده و هر خطا رو تو چت نشون میده
#   - return_lastrowid حذف شد؛ آیدی پلن با SELECT گرفته میشه
#   - INSERT فقط روی ستون‌هایی انجام میشه که تو جدول وجود دارن
#   - حذف پلن، گزینه‌های حجمیِ اون رو هم پاک می‌کنه
# ============================================================

import traceback

from telebot import types

from config import bot
from core import db_execute, now
from core import admin_only, admin_only_call
from core import admin_keyboard
import core as cc


_state__admin_reseller = {}  # chat_id -> dict (فقط برای فلوی ساخت/ویرایش پلن نمایندگی)


def _fmt_gb(value):
    value = value or 0
    return int(value) if float(value) == int(value) else round(value, 2)


def render(chat_id, text, kb, message_id=None):
    if message_id:
        try:
            bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
            return message_id
        except Exception:
            pass
    sent = cc.show(chat_id, text, key="admin_menu", reply_markup=kb, parse_mode="HTML")
    return sent.message_id if sent else None


def _back_markup(cb, label="🔙 بازگشت"):
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton(label, callback_data=cb))
    return m


def _report_error(chat_id, where, exc):
    """خطا رو تو لاگ سرور چاپ می‌کنه و متنش رو تو چت نشون میده."""
    traceback.print_exc()
    try:
        bot.send_message(
            chat_id,
            f"⚠️ خطا ({where}):\n<code>{type(exc).__name__}: {exc}</code>",
            parse_mode="HTML"
        )
    except Exception:
        pass


# ============================================================
# ENTRY
# ============================================================

@bot.message_handler(func=lambda m: m.text == "🤝 مدیریت نمایندگان")
@admin_only
def admin_reseller_entry(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    cc.drop(message)
    render_main_menu(message.chat.id)


def render_main_menu(chat_id, message_id=None):
    resellers_count = db_execute(
        "SELECT COUNT(DISTINCT user_id) c FROM reseller_panels", fetchone=True
    )["c"]
    plans_count = db_execute(
        "SELECT COUNT(*) c FROM reseller_plans WHERE active=1", fetchone=True
    )["c"]
    total_remaining = db_execute(
        "SELECT COALESCE(SUM(balance),0) t FROM reseller_panels", fetchone=True
    )["t"]

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("💎 پلن‌های نمایندگی", callback_data="ares:plans"))
    kb.add(types.InlineKeyboardButton("👥 لیست نماینده‌ها", callback_data="ares:list:0"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به منوی مدیریت", callback_data="adm_back"))

    text = (
        "🤝 <b>مدیریت نمایندگی</b>\n\n"
        f"💎 پلن‌های فعال: <b>{plans_count}</b>\n"
        f"👥 تعداد نماینده: <b>{resellers_count}</b>\n"
        f"📊 مجموع حجم باقیمانده‌ی همه: <b>{_fmt_gb(total_remaining)} GB</b>"
    )
    render(chat_id, text, kb, message_id)


@bot.callback_query_handler(func=lambda c: c.data == "ares:menu")
@admin_only_call
def cb_ares_menu(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _state__admin_reseller.pop(call.message.chat.id, None)
    render_main_menu(call.message.chat.id, call.message.message_id)


# ============================================================
# PLAN LIST
# ============================================================

def render_plan_list(chat_id, message_id=None):
    plans = db_execute("""
    SELECT reseller_plans.*, panels.name AS panel_name
    FROM reseller_plans
    LEFT JOIN panels ON panels.id = reseller_plans.panel_id
    ORDER BY reseller_plans.id DESC
    """, fetchall=True) or []

    kb = types.InlineKeyboardMarkup()
    for p in plans:
        icon = "🟢" if p["active"] else "🔴"
        kb.add(types.InlineKeyboardButton(
            f"{icon} {p['name']} | {p['panel_name'] or '---'}",
            callback_data=f"ares:plan:{p['id']}"
        ))
    kb.add(types.InlineKeyboardButton("➕ افزودن پلن جدید", callback_data="ares:plan_new"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="ares:menu"))

    text = "💎 <b>پلن‌های نمایندگی</b>\n\n" + ("روی هرکدوم بزن برای ویرایش:" if plans else "هنوز پلنی نساختی.")
    render(chat_id, text, kb, message_id)


@bot.callback_query_handler(func=lambda c: c.data == "ares:plans")
@admin_only_call
def cb_ares_plans(call):
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _state__admin_reseller.pop(call.message.chat.id, None)
    render_plan_list(call.message.chat.id, call.message.message_id)


# ============================================================
# PLAN DETAIL / EDIT
# ============================================================

def _plan_tiers(plan_id):
    return db_execute(
        "SELECT * FROM reseller_plan_tiers WHERE plan_id=? ORDER BY sort_order, volume_gb",
        (plan_id,), fetchall=True
    ) or []


def render_plan_detail(chat_id, plan_id, message_id=None):
    p = db_execute("""
    SELECT reseller_plans.*, panels.name AS panel_name
    FROM reseller_plans
    LEFT JOIN panels ON panels.id = reseller_plans.panel_id
    WHERE reseller_plans.id=?
    """, (plan_id,), fetchone=True)

    if not p:
        render(chat_id, "❌ این پلن دیگه وجود نداره.", _back_markup("ares:plans"), message_id)
        return

    tiers = _plan_tiers(plan_id)
    custom_on = bool(p["price_per_gb"] and p["price_per_gb"] > 0)

    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("✏️ نام", callback_data=f"ares:pedit:name:{plan_id}"))
    kb.add(types.InlineKeyboardButton("🔁 تغییر پنل", callback_data=f"ares:pedit:panel:{plan_id}"))

    for t in tiers:
        kb.row(
            types.InlineKeyboardButton(
                f"📦 {_fmt_gb(t['volume_gb'])}GB — {t['price']:,} تومان",
                callback_data=f"ares:tier_noop:{t['id']}"
            ),
            types.InlineKeyboardButton("🗑", callback_data=f"ares:tier_del_ask:{t['id']}:{plan_id}"),
        )
    kb.add(types.InlineKeyboardButton("➕ افزودن حجم آماده", callback_data=f"ares:tier_new:{plan_id}"))

    custom_label = (
        f"💬 حجم دلخواه: فعال ({p['price_per_gb']:,} ت/گیگ، حداقل {_fmt_gb(p['custom_min_gb'] or 300)}GB)"
        if custom_on else "💬 حجم دلخواه: غیرفعال"
    )
    kb.add(types.InlineKeyboardButton(custom_label, callback_data=f"ares:custom_set:{plan_id}"))
    if custom_on:
        kb.add(types.InlineKeyboardButton("🚫 غیرفعال کردن حجم دلخواه", callback_data=f"ares:custom_off:{plan_id}"))

    kb.add(types.InlineKeyboardButton(
        "🔴 غیرفعال کردن کل پلن" if p["active"] else "🟢 فعال کردن کل پلن",
        callback_data=f"ares:ptoggle:{plan_id}"
    ))
    kb.add(types.InlineKeyboardButton("🗑 حذف پلن", callback_data=f"ares:pdel_ask:{plan_id}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت به لیست", callback_data="ares:plans"))

    lines = [
        f"💎 <b>{p['name']}</b>\n",
        f"وضعیت: {'🟢 فعال' if p['active'] else '🔴 غیرفعال'}",
        f"🖥 پنل: {p['panel_name'] or '---'}",
        "⏳ بدون محدودیت زمانی\n",
    ]
    if not tiers and not custom_on:
        lines.append("⚠️ هنوز هیچ گزینه‌ی خریدی (حجم آماده یا دلخواه) نداره؛ نماینده چیزی برای انتخاب نمی‌بینه.")
    else:
        lines.append(f"📦 {len(tiers)} گزینه‌ی حجم آماده تعریف شده.")
        lines.append("💬 حجم دلخواه " + ("فعاله." if custom_on else "غیرفعاله."))

    render(chat_id, "\n".join(lines), kb, message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:tier_noop:"))
@admin_only_call
def cb_ares_tier_noop(call):
    bot.answer_callback_query(call.id, "برای حذف، روی 🗑 کنارش بزن.")


# ---------------- ADD TIER ----------------

@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:tier_new:"))
@admin_only_call
def cb_ares_tier_new(call):
    bot.answer_callback_query(call.id)
    plan_id = int(call.data.split(":")[2])
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _state__admin_reseller[chat_id] = {"flow": "tier_new", "plan_id": plan_id, "data": {}}
    render(chat_id, "📊 حجم این گزینه رو به گیگابایت بفرست (فقط عدد، مثلاً 750):",
           _back_markup(f"ares:plan:{plan_id}"), call.message.message_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _tier_new_volume)


def _tier_new_volume(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _state__admin_reseller.get(chat_id)
    if not st or st.get("flow") != "tier_new":
        return
    screen_id = cc.get_screen(chat_id, "admin_menu")
    plan_id = st["plan_id"]
    try:
        value = float((message.text or "").strip().replace(",", "."))
        if value <= 0:
            raise ValueError
    except ValueError:
        render(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", _back_markup(f"ares:plan:{plan_id}"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _tier_new_volume)
        return
    st["data"]["volume_gb"] = value
    render(chat_id, "💰 قیمت این گزینه رو به تومان بفرست (فقط عدد):", _back_markup(f"ares:plan:{plan_id}"), screen_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _tier_new_price)


def _tier_new_price(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _state__admin_reseller.get(chat_id)
    if not st or st.get("flow") != "tier_new":
        return
    screen_id = cc.get_screen(chat_id, "admin_menu")
    plan_id = st["plan_id"]
    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0:
        render(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", _back_markup(f"ares:plan:{plan_id}"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _tier_new_price)
        return

    try:
        db_execute("""
        INSERT INTO reseller_plan_tiers (plan_id, volume_gb, price, sort_order, created_at)
        VALUES (?, ?, ?, 0, ?)
        """, (plan_id, st["data"]["volume_gb"], int(text), now()))
    except Exception as e:
        _state__admin_reseller.pop(chat_id, None)
        _report_error(chat_id, "افزودن حجم آماده", e)
        return

    _state__admin_reseller.pop(chat_id, None)
    render_plan_detail(chat_id, plan_id, screen_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:tier_del_ask:"))
@admin_only_call
def cb_ares_tier_del_ask(call):
    bot.answer_callback_query(call.id)
    _, _, tier_id, plan_id = call.data.split(":")
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ بله", callback_data=f"ares:tier_del_go:{tier_id}:{plan_id}"),
        types.InlineKeyboardButton("❌ نه", callback_data=f"ares:plan:{plan_id}")
    )
    render(call.message.chat.id, "این گزینه‌ی حجم حذف بشه؟", kb, call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:tier_del_go:"))
@admin_only_call
def cb_ares_tier_del_go(call):
    bot.answer_callback_query(call.id, "🗑 حذف شد.")
    _, _, tier_id, plan_id = call.data.split(":")
    db_execute("DELETE FROM reseller_plan_tiers WHERE id=?", (int(tier_id),))
    render_plan_detail(call.message.chat.id, int(plan_id), call.message.message_id)


# ---------------- CUSTOM VOLUME (price per GB + minimum) ----------------

@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:custom_off:"))
@admin_only_call
def cb_ares_custom_off(call):
    bot.answer_callback_query(call.id, "✅ حجم دلخواه غیرفعال شد.")
    plan_id = int(call.data.split(":")[2])
    db_execute("UPDATE reseller_plans SET price_per_gb=0 WHERE id=?", (plan_id,))
    render_plan_detail(call.message.chat.id, plan_id, call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:custom_set:"))
@admin_only_call
def cb_ares_custom_set(call):
    bot.answer_callback_query(call.id)
    plan_id = int(call.data.split(":")[2])
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _state__admin_reseller[chat_id] = {"flow": "custom_set", "plan_id": plan_id, "data": {}}
    render(
        chat_id,
        "💬 برای «حجم دلخواه»، قیمت هر گیگ رو به تومان بفرست (فقط عدد):",
        _back_markup(f"ares:plan:{plan_id}"), call.message.message_id
    )
    bot.register_next_step_handler_by_chat_id(chat_id, _custom_set_price)


def _custom_set_price(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _state__admin_reseller.get(chat_id)
    if not st or st.get("flow") != "custom_set":
        return
    screen_id = cc.get_screen(chat_id, "admin_menu")
    plan_id = st["plan_id"]
    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0:
        render(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", _back_markup(f"ares:plan:{plan_id}"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _custom_set_price)
        return
    st["data"]["price_per_gb"] = int(text)
    render(
        chat_id,
        "📏 حداقل حجم مجاز برای خرید دلخواه رو به گیگ بفرست (مثلاً 300):",
        _back_markup(f"ares:plan:{plan_id}"), screen_id
    )
    bot.register_next_step_handler_by_chat_id(chat_id, _custom_set_min)


def _custom_set_min(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _state__admin_reseller.get(chat_id)
    if not st or st.get("flow") != "custom_set":
        return
    screen_id = cc.get_screen(chat_id, "admin_menu")
    plan_id = st["plan_id"]
    text = (message.text or "").strip()
    if not text.isdigit() or int(text) <= 0:
        render(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", _back_markup(f"ares:plan:{plan_id}"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _custom_set_min)
        return

    try:
        db_execute(
            "UPDATE reseller_plans SET price_per_gb=?, custom_min_gb=? WHERE id=?",
            (st["data"]["price_per_gb"], int(text), plan_id)
        )
    except Exception as e:
        _state__admin_reseller.pop(chat_id, None)
        _report_error(chat_id, "حجم دلخواه", e)
        return

    _state__admin_reseller.pop(chat_id, None)
    render_plan_detail(chat_id, plan_id, screen_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:plan:"))
@admin_only_call
def cb_ares_plan_detail(call):
    bot.answer_callback_query(call.id)
    plan_id = int(call.data.split(":")[2])
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _state__admin_reseller.pop(call.message.chat.id, None)
    render_plan_detail(call.message.chat.id, plan_id, call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:ptoggle:"))
@admin_only_call
def cb_ares_ptoggle(call):
    plan_id = int(call.data.split(":")[2])
    p = db_execute("SELECT active FROM reseller_plans WHERE id=?", (plan_id,), fetchone=True)
    if not p:
        bot.answer_callback_query(call.id, "پیدا نشد.", show_alert=True)
        return
    bot.answer_callback_query(call.id, "✅ تغییر کرد.")
    db_execute("UPDATE reseller_plans SET active=? WHERE id=?", (0 if p["active"] else 1, plan_id))
    render_plan_detail(call.message.chat.id, plan_id, call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:pdel_ask:"))
@admin_only_call
def cb_ares_pdel_ask(call):
    bot.answer_callback_query(call.id)
    plan_id = int(call.data.split(":")[2])
    kb = types.InlineKeyboardMarkup()
    kb.row(
        types.InlineKeyboardButton("✅ بله، حذف کن", callback_data=f"ares:pdel_go:{plan_id}"),
        types.InlineKeyboardButton("❌ نه", callback_data=f"ares:plan:{plan_id}")
    )
    render(
        call.message.chat.id,
        "⚠️ حذف پلن فقط جلوی خرید جدید از روش رو می‌گیره؛ استخرهایی که قبلاً از این پلن پر شدن دست‌نخورده می‌مونن.\n\nمطمئنی؟",
        kb, call.message.message_id
    )


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:pdel_go:"))
@admin_only_call
def cb_ares_pdel_go(call):
    bot.answer_callback_query(call.id, "🗑 حذف شد.")
    plan_id = int(call.data.split(":")[2])
    try:
        db_execute("DELETE FROM reseller_plan_tiers WHERE plan_id=?", (plan_id,))
        db_execute("DELETE FROM reseller_plans WHERE id=?", (plan_id,))
        render_plan_list(call.message.chat.id, call.message.message_id)
    except Exception as e:
        _report_error(call.message.chat.id, "حذف پلن", e)


# ---------------- EDIT FIELDS (name) ----------------

_FIELD_PROMPTS = {
    "name": "✏️ اسم جدید پلن رو بفرست:",
}


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:pedit:") and c.data.split(":")[2] != "panel")
@admin_only_call
def cb_ares_pedit_start(call):
    _, _, field, plan_id = call.data.split(":")
    plan_id = int(plan_id)
    chat_id = call.message.chat.id

    if field not in _FIELD_PROMPTS:
        bot.answer_callback_query(call.id, "فیلد نامعتبر.", show_alert=True)
        return

    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(chat_id)
    render(chat_id, _FIELD_PROMPTS[field], _back_markup(f"ares:plan:{plan_id}"), call.message.message_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _pedit_save, field, plan_id)


def _pedit_save(message, field, plan_id):
    chat_id = message.chat.id
    cc.drop(message)
    text = (message.text or "").strip()
    screen_id = cc.get_screen(chat_id, "admin_menu")

    if field == "name":
        if not text:
            render(chat_id, "❌ نام خالیه. دوباره بفرست:", _back_markup(f"ares:plan:{plan_id}"), screen_id)
            bot.register_next_step_handler_by_chat_id(chat_id, _pedit_save, field, plan_id)
            return
        db_execute("UPDATE reseller_plans SET name=? WHERE id=?", (text[:60], plan_id))

    render_plan_detail(chat_id, plan_id, screen_id)


# ---------------- EDIT / PICK PANEL ----------------

def _panel_pick_markup(cb_prefix, extra=""):
    panels = db_execute("SELECT * FROM panels WHERE active=1 ORDER BY name", fetchall=True) or []
    kb = types.InlineKeyboardMarkup()
    for p in panels:
        kb.add(types.InlineKeyboardButton(p["name"], callback_data=f"{cb_prefix}:{p['id']}"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data=extra or "ares:plans"))
    return kb, bool(panels)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:pedit:panel:"))
@admin_only_call
def cb_ares_pedit_panel(call):
    bot.answer_callback_query(call.id)
    plan_id = int(call.data.split(":")[3])
    kb, has_panels = _panel_pick_markup(f"ares:ppanel:{plan_id}", extra=f"ares:plan:{plan_id}")
    text = "🔁 پنل مبدا جدید رو انتخاب کن:" if has_panels else "📭 هیچ پنل فعالی نداری."
    render(call.message.chat.id, text, kb, call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:ppanel:"))
@admin_only_call
def cb_ares_ppanel_set(call):
    bot.answer_callback_query(call.id, "✅ پنل عوض شد.")
    _, _, plan_id, panel_id = call.data.split(":")
    db_execute("UPDATE reseller_plans SET panel_id=? WHERE id=?", (int(panel_id), int(plan_id)))
    render_plan_detail(call.message.chat.id, int(plan_id), call.message.message_id)


# ---------------- NEW PLAN WIZARD ----------------

@bot.callback_query_handler(func=lambda c: c.data == "ares:plan_new")
@admin_only_call
def cb_ares_plan_new(call):
    bot.answer_callback_query(call.id)
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _state__admin_reseller[chat_id] = {"flow": "rplan_new", "data": {}}
    render(chat_id, "✏️ اسم پلن رو بفرست (مثلاً «مولتی‌لوکیشن ۵۰۰ گیگ»):", _back_markup("ares:plans"), call.message.message_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _new_plan_name)


def _check_new_flow(chat_id):
    st = _state__admin_reseller.get(chat_id)
    return st if st and st.get("flow") == "rplan_new" else None


def _new_plan_name(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _check_new_flow(chat_id)
    if not st:
        return
    name = (message.text or "").strip()
    screen_id = cc.get_screen(chat_id, "admin_menu")
    if not name:
        render(chat_id, "❌ اسم خالیه. دوباره بفرست:", _back_markup("ares:plans"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _new_plan_name)
        return
    st["data"]["name"] = name[:60]

    kb, has_panels = _panel_pick_markup("ares:pnpanel")
    if not has_panels:
        render(chat_id, "📭 اول باید حداقل یه پنل فعال داشته باشی.", _back_markup("ares:plans"), screen_id)
        _state__admin_reseller.pop(chat_id, None)
        return
    render(chat_id, "🖥 این پلن از کدوم پنل حجم بده؟", kb, screen_id)


def _reseller_plans_columns():
    """اسم ستون‌های واقعیِ جدول reseller_plans رو برمی‌گردونه (یا None اگه نشد)."""
    try:
        rows = db_execute("PRAGMA table_info(reseller_plans)", fetchall=True) or []
        cols = {r["name"] for r in rows}
        return cols or None
    except Exception:
        return None


def _insert_reseller_plan(name, panel_id):
    """
    پلن جدید رو می‌سازه و فقط ستون‌هایی رو پر می‌کنه که تو جدول هستن.
    آیدی پلن رو با SELECT برمی‌گردونه.
    """
    values = {
        "name": name,
        "price": 0,
        "capacity": 0,
        "duration": 0,
        "active": 1,
        "panel_id": panel_id,
        "volume_gb": 0,
        "created_at": now(),
    }
    existing = _reseller_plans_columns()
    if existing:
        values = {k: v for k, v in values.items() if k in existing}

    cols = list(values.keys())
    placeholders = ", ".join("?" for _ in cols)
    db_execute(
        f"INSERT INTO reseller_plans ({', '.join(cols)}) VALUES ({placeholders})",
        tuple(values[c] for c in cols)
    )

    row = db_execute(
        "SELECT id FROM reseller_plans WHERE name=? AND panel_id=? ORDER BY id DESC LIMIT 1",
        (name, panel_id), fetchone=True
    )
    return row["id"] if row else None


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:pnpanel:"))
@admin_only_call
def cb_ares_pnpanel(call):
    chat_id = call.message.chat.id
    st = _check_new_flow(chat_id)
    if not st:
        bot.answer_callback_query(call.id, "⛔ این مرحله منقضی شده.", show_alert=True)
        return

    # اول به تلگرام جواب بده تا دکمه گیر نکنه، حتی اگه بعدش خطا بیاد
    bot.answer_callback_query(call.id, "⏳ در حال ساخت پلن...")

    try:
        panel_id = int(call.data.split(":")[2])
        data = st["data"]

        new_id = _insert_reseller_plan(data["name"], panel_id)
        _state__admin_reseller.pop(chat_id, None)

        if new_id:
            render_plan_detail(chat_id, new_id, call.message.message_id)
        else:
            render_plan_list(chat_id, call.message.message_id)
    except Exception as e:
        _report_error(chat_id, "ساخت پلن نمایندگی", e)


# ============================================================
# RESELLERS LIST
# ============================================================

RES_PAGE_SIZE = 8


def render_reseller_list(chat_id, page, message_id=None):
    rows = db_execute("""
    SELECT reseller_panels.user_id, users.telegram_id, users.username,
           COALESCE(SUM(reseller_panels.balance), 0) AS total_balance,
           COUNT(DISTINCT reseller_panels.id) AS pools
    FROM reseller_panels
    LEFT JOIN users ON users.id = reseller_panels.user_id
    GROUP BY reseller_panels.user_id
    ORDER BY total_balance DESC
    """, fetchall=True) or []

    total = len(rows)
    start = page * RES_PAGE_SIZE
    page_rows = rows[start:start + RES_PAGE_SIZE]

    kb = types.InlineKeyboardMarkup()
    for r in page_rows:
        label = f"@{r['username']}" if r["username"] else str(r["telegram_id"])
        kb.add(types.InlineKeyboardButton(
            f"👤 {label} | {_fmt_gb(r['total_balance'])}GB | {r['pools']} پنل",
            callback_data=f"ares:rv:{r['user_id']}:{page}"
        ))

    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ قبلی", callback_data=f"ares:list:{page-1}"))
    if start + RES_PAGE_SIZE < total:
        nav.append(types.InlineKeyboardButton("بعدی ➡️", callback_data=f"ares:list:{page+1}"))
    if nav:
        kb.row(*nav)

    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="ares:menu"))

    text = f"👥 <b>نماینده‌ها</b>\n\n{total} نفر" if rows else "📭 هنوز هیچ نماینده‌ای حجم نخریده."
    render(chat_id, text, kb, message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:list:"))
@admin_only_call
def cb_ares_list(call):
    bot.answer_callback_query(call.id)
    page = int(call.data.split(":")[2])
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    render_reseller_list(call.message.chat.id, page, call.message.message_id)


# ============================================================
# RESELLER DETAIL (pools + manual adjust + customers count)
# ============================================================

def render_reseller_detail(chat_id, reseller_user_id, back_page, message_id=None):
    user = db_execute("SELECT * FROM users WHERE id=?", (reseller_user_id,), fetchone=True)
    pools = db_execute("""
    SELECT reseller_panels.*, panels.name AS panel_name
    FROM reseller_panels
    LEFT JOIN panels ON panels.id = reseller_panels.panel_id
    WHERE reseller_panels.user_id=?
    ORDER BY reseller_panels.id
    """, (reseller_user_id,), fetchall=True) or []

    customers = db_execute(
        "SELECT COUNT(*) c FROM services WHERE reseller_id=?", (reseller_user_id,), fetchone=True
    )["c"]
    active_customers = db_execute(
        "SELECT COUNT(*) c FROM services WHERE reseller_id=? AND status='active'", (reseller_user_id,), fetchone=True
    )["c"]

    label = f"@{user['username']}" if user and user["username"] else (user["telegram_id"] if user else "---")

    lines = [
        f"👤 <b>نماینده: {label}</b>\n",
        f"🆔 Telegram ID: <code>{user['telegram_id'] if user else '---'}</code>",
        f"👥 مشتری‌ها: {active_customers} فعال از {customers} کل\n",
        "🖥 <b>استخرها:</b>"
    ]
    kb = types.InlineKeyboardMarkup()
    for pool in pools:
        used = (pool["total_purchased"] or 0) - (pool["balance"] or 0)
        lines.append(
            f"\n🔹 {pool['panel_name'] or '---'}\n"
            f"   باقیمانده: {_fmt_gb(pool['balance'])} GB از {_fmt_gb(pool['total_purchased'])} GB خریداری‌شده\n"
            f"   مصرف‌شده: {_fmt_gb(used)} GB | {'🟢 فعال' if pool['active'] else '🔴 غیرفعال (تموم‌شده)'}"
        )
        kb.row(
            types.InlineKeyboardButton(f"➕ افزودن دستی ({pool['panel_name']})", callback_data=f"ares:padj:{pool['id']}:add"),
            types.InlineKeyboardButton(f"➖ کم کردن دستی ({pool['panel_name']})", callback_data=f"ares:padj:{pool['id']}:sub"),
        )

    kb.add(types.InlineKeyboardButton("🔙 بازگشت به لیست", callback_data=f"ares:list:{back_page}"))

    render(chat_id, "\n".join(lines), kb, message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:rv:"))
@admin_only_call
def cb_ares_rv(call):
    bot.answer_callback_query(call.id)
    _, _, reseller_user_id, back_page = call.data.split(":")
    render_reseller_detail(call.message.chat.id, int(reseller_user_id), int(back_page), call.message.message_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:padj:") and not c.data.startswith("ares:padj_cancel:"))
@admin_only_call
def cb_ares_padj_start(call):
    bot.answer_callback_query(call.id)
    _, _, pool_id, direction = call.data.split(":")
    pool_id = int(pool_id)
    chat_id = call.message.chat.id

    bot.clear_step_handler_by_chat_id(chat_id)
    _state__admin_reseller[chat_id] = {"flow": "radj", "pool_id": pool_id, "direction": direction}

    prompt = "➕ چند گیگ اضافه بشه؟ (فقط عدد)" if direction == "add" else "➖ چند گیگ کم بشه؟ (فقط عدد)"
    render(chat_id, prompt, _back_markup(f"ares:padj_cancel:{pool_id}"), call.message.message_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _padj_save)


@bot.callback_query_handler(func=lambda c: c.data.startswith("ares:padj_cancel:"))
@admin_only_call
def cb_ares_padj_cancel(call):
    bot.answer_callback_query(call.id)
    pool_id = int(call.data.split(":")[2])
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _state__admin_reseller.pop(call.message.chat.id, None)
    pool = db_execute("SELECT user_id FROM reseller_panels WHERE id=?", (pool_id,), fetchone=True)
    if pool:
        render_reseller_detail(call.message.chat.id, pool["user_id"], 0, call.message.message_id)


def _padj_save(message):
    chat_id = message.chat.id
    cc.drop(message)
    st = _state__admin_reseller.get(chat_id)
    if not st or st.get("flow") != "radj":
        return

    screen_id = cc.get_screen(chat_id, "admin_menu")
    text = (message.text or "").strip().replace(",", ".")
    try:
        value = float(text)
        if value <= 0:
            raise ValueError
    except ValueError:
        render(chat_id, "❌ فقط عدد بزرگ‌تر از صفر بفرست:", _back_markup(f"ares:padj_cancel:{st['pool_id']}"), screen_id)
        bot.register_next_step_handler_by_chat_id(chat_id, _padj_save)
        return

    pool = db_execute("SELECT * FROM reseller_panels WHERE id=?", (st["pool_id"],), fetchone=True)
    if not pool:
        _state__admin_reseller.pop(chat_id, None)
        render(chat_id, "❌ این استخر دیگه وجود نداره.", _back_markup("ares:menu"), screen_id)
        return

    if st["direction"] == "add":
        new_balance = (pool["balance"] or 0) + value
        new_total = (pool["total_purchased"] or 0) + value
    else:
        new_balance = max(0, (pool["balance"] or 0) - value)
        new_total = pool["total_purchased"] or 0

    db_execute(
        "UPDATE reseller_panels SET balance=?, total_purchased=?, active=1, updated_at=? WHERE id=?",
        (new_balance, new_total, now(), pool["id"])
    )

    _state__admin_reseller.pop(chat_id, None)
    render_reseller_detail(chat_id, pool["user_id"], 0, screen_id)


# ==================== admin_payment_settings ====================
# ============================================================
# admin_payment_settings.py
# نمای کلی پرداخت‌ها و تنظیم شماره کارت
# ============================================================

from config import bot
from core import db_execute, get_setting, set_setting
from core import admin_only


@bot.message_handler(func=lambda m: m.text == "💰 پرداخت‌ها")
@admin_only
def admin_payments(message):
    pending = db_execute(
        "SELECT COUNT(*) c FROM payments WHERE status='pending'",
        fetchone=True
    )["c"]

    approved = db_execute("""
    SELECT COALESCE(SUM(amount),0) total
    FROM payments
    WHERE status='approved'
    """, fetchone=True)["total"]

    bot.send_message(
        message.chat.id,
        "💰 <b>مدیریت پرداخت‌ها</b>\n\n"
        f"⏳ در انتظار بررسی: {pending}\n"
        f"✅ مجموع پرداخت تأییدشده: {approved:,} تومان"
    )


@bot.message_handler(func=lambda m: m.text == "💳 تنظیمات پرداخت")
@admin_only
def payment_settings(message):
    mode = get_setting("payment_mode", "manual")
    card = get_setting("card_number", "")
    holder = get_setting("card_holder", "")
    manual = get_setting("manual_payment_enabled", "1")
    online = get_setting("online_payment_enabled", "0")

    bot.send_message(
        message.chat.id,
        "💳 <b>تنظیمات پرداخت</b>\n\n"
        f"⚙️ حالت: {mode}\n"
        f"💳 کارت به کارت: {'فعال' if manual == '1' else 'غیرفعال'}\n"
        f"🌐 آنلاین: {'فعال' if online == '1' else 'غیرفعال'}\n"
        f"💳 کارت: {card or 'تنظیم نشده'}\n"
        f"👤 صاحب کارت: {holder or 'تنظیم نشده'}\n\n"
        "برای تغییر شماره کارت از دستور /setcard استفاده کنید."
    )


@bot.message_handler(commands=["setcard"])
@admin_only
def setcard(message):
    bot.send_message(message.chat.id, "💳 شماره کارت را ارسال کنید:")
    bot.register_next_step_handler(message, setcard_number)


def setcard_number(message):
    set_setting("card_number", message.text.strip())
    bot.send_message(message.chat.id, "👤 نام صاحب کارت را ارسال کنید:")
    bot.register_next_step_handler(message, setcard_holder)


def setcard_holder(message):
    set_setting("card_holder", message.text.strip())
    bot.send_message(message.chat.id, "✅ اطلاعات کارت ذخیره شد.")


# ==================== admin_broadcast ====================
# ============================================================
# admin_broadcast.py
# ارسال پیام همگانی (با دکمه‌های سفارشی + قابلیت حذف از همه)
# + تنظیمات عضویت اجباری
#
# منطق کلی:
#   - کل مسیر هر بخش روی «یک پیام واحد» با edit_message_text پیش می‌ره.
#   - پیام‌هایی که خود ادمین برای وارد کردن مقدار می‌فرسته، بلافاصله
#     بعد از پردازش پاک میشن.
#   - زنجیره‌ی بازگشت: فقط مرحله‌ی اول (گرفتن متن پیام) دکمه‌ی
#     «بازگشت به منوی مدیریت» داره. همه‌ی مراحل بعدی فقط یک دکمه‌ی
#     «🔙 بازگشت» دارن که دقیقاً به مرحله‌ی قبل از خودشون برمی‌گردن.
#   - هر جا از یه مرحله خارج/کنسل میشیم، next_step_handler همون چت رو
#     هم پاک می‌کنیم تا هیچ‌وقت پیام بعدی (مثلاً /start) رو قورت نده.
# ============================================================

import html
import json
import logging
import os
import threading
import time
from datetime import datetime

from telebot import types

from config import bot
from core import db_execute, get_setting, set_setting
from core import admin_only, admin_only_call
from core import admin_keyboard
from user import MENU_SHORTCUTS
import core as cc


# state هر ادمین: chat_id -> dict
# fj  -> تنظیمات عضویت اجباری
# bc  -> ارسال همگانی
_state__admin_broadcast = {}

# سوابق پیام‌های همگانی روی فایل ذخیره میشه (با ری‌استارت ربات هم از بین نمیره)
# هر آیتم: {"id", "ts", "text", "sent", "failed", "recipients": [[chat_id, msg_id], ...], "deleted"}
_HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "broadcast_history.json")
_HISTORY_KEEP = 20
_hist_lock = threading.Lock()


def _hist_load():
    try:
        with open(_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []


def _hist_save(items):
    try:
        tmp = _HISTORY_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(tmp, _HISTORY_FILE)
    except Exception as e:
        logging.warning("Broadcast history save: %s", e)


def _hist_add(text, recipients, sent, failed):
    with _hist_lock:
        items = _hist_load()
        new_id = max([i.get("id", 0) for i in items], default=0) + 1
        items.append({
            "id": new_id,
            "ts": datetime.now().strftime("%m/%d %H:%M"),
            "text": text,
            "sent": sent,
            "failed": failed,
            "recipients": [list(r) for r in recipients],
            "deleted": False,
        })
        _hist_save(items[-_HISTORY_KEEP:])
        return new_id


def _hist_get(bcid):
    for i in _hist_load():
        if i.get("id") == bcid:
            return i
    return None


def _hist_update(bcid, **fields):
    with _hist_lock:
        items = _hist_load()
        for i in items:
            if i.get("id") == bcid:
                i.update(fields)
        _hist_save(items)


def _ensure_bc_state(call):
    """اگه ربات ری‌استارت شده یا state پریده، از روی همین پیام دوباره می‌سازیم."""
    chat_id = call.message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    if not st or st.get("flow") != "bc":
        st = {"flow": "bc", "text": None, "rows": [[]]}
        _state__admin_broadcast[chat_id] = st
    st["msg_id"] = call.message.message_id
    return st

_bot_username = None


def _get_bot_username():
    global _bot_username
    if _bot_username is None:
        try:
            _bot_username = bot.get_me().username or None
        except Exception:
            _bot_username = None
    return _bot_username or ""


def _safe_delete(message):
    try:
        bot.delete_message(message.chat.id, message.message_id)
    except Exception:
        pass


def _check_state(call, flow):
    st = _state__admin_broadcast.get(call.message.chat.id)
    if not st or st.get("flow") != flow:
        bot.answer_callback_query(
            call.id,
            "⛔ این مرحله منقضی شده، دوباره از منو وارد شو.",
            show_alert=True
        )
        return False
    return True


def _fmt_duration(seconds):
    seconds = int(seconds)
    m, s = divmod(seconds, 60)
    if m:
        return f"{m} دقیقه و {s} ثانیه"
    return f"{s} ثانیه"


def _go_admin_menu(call):
    chat_id = call.message.chat.id

    bot.clear_step_handler_by_chat_id(chat_id)

    try:
        bot.delete_message(chat_id, call.message.message_id)
    except Exception:
        pass

    _state__admin_broadcast.pop(chat_id, None)

    cc.show(
        chat_id,
        "🏠 منوی مدیریت",
        key="admin_menu",
        reply_markup=admin_keyboard()
    )

    bot.answer_callback_query(call.id)


def _clean_before_flow(message):
    """قبل از شروع یه بخش جدید از منوی ادمین: پیام دکمه‌ی خود ادمین،
    صفحه‌ی مرحله‌ی قبلی و پیام «منوی مدیریت» رو پاک می‌کنیم."""
    chat_id = message.chat.id
    cc.drop(message)
    old = _state__admin_broadcast.pop(chat_id, None)
    if old and old.get("msg_id"):
        cc.safe_delete(chat_id, old["msg_id"])
    cc.drop_screen(chat_id, "admin_menu")


@bot.callback_query_handler(func=lambda c: c.data in ("adm_back", "bc_cancel"))
@admin_only_call
def cb_back_to_admin(call):
    _go_admin_menu(call)


# ============================================================
# FORCE JOIN SETTINGS
# ============================================================

def _fj_text():
    enabled = get_setting("force_join_enabled", "0")
    channel = get_setting("force_join_channel", "").strip()
    url = get_setting("force_join_url", "").strip()
    name = get_setting("force_join_button_text", "").strip() or "📢 عضویت در کانال"

    msg_preview = get_setting("force_join_message_text", "").strip()
    if not msg_preview:
        msg_preview = "(پیش‌فرض جذاب داخلی)"
    elif len(msg_preview) > 60:
        msg_preview = msg_preview[:60] + "…"

    return (
        "📢 <b>تنظیمات عضویت اجباری</b>\n\n"
        f"وضعیت: {'✅ فعال' if enabled == '1' else '❌ غیرفعال'}\n"
        f"آیدی کانال: <code>{channel or '---'}</code>\n"
        f"لینک کانال: {url or '---'}\n"
        f"متن دکمه: {name}\n"
        f"متن پیام به کاربر: {msg_preview}\n\n"
        "برای تغییر هرکدوم روی دکمه‌ی مربوطه بزن."
    )


def _fj_menu_markup():
    enabled = get_setting("force_join_enabled", "0")

    m = types.InlineKeyboardMarkup()
    m.row(
        types.InlineKeyboardButton(
            "🔴 غیرفعال کردن" if enabled == "1" else "🟢 فعال کردن",
            callback_data="fj_toggle"
        )
    )
    m.row(types.InlineKeyboardButton("🆔 تنظیم آیدی کانال", callback_data="fj_set_channel"))
    m.row(types.InlineKeyboardButton("🔗 تنظیم لینک کانال", callback_data="fj_set_url"))
    m.row(types.InlineKeyboardButton("✏️ تنظیم متن دکمه", callback_data="fj_set_name"))
    m.row(types.InlineKeyboardButton("📝 تنظیم متن پیام", callback_data="fj_set_message"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت به منوی مدیریت", callback_data="adm_back"))
    return m


def _fj_back_markup():
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="fj_menu"))
    return m


def _fj_render(chat_id):
    st = _state__admin_broadcast.get(chat_id)
    if not st:
        return
    try:
        bot.edit_message_text(
            _fj_text(), chat_id, st["msg_id"],
            reply_markup=_fj_menu_markup(), parse_mode="HTML"
        )
    except Exception:
        pass


@bot.message_handler(func=lambda m: m.text == "📢 عضویت اجباری")
@admin_only
def admin_force_join(message):
    bot.clear_step_handler_by_chat_id(message.chat.id)
    _clean_before_flow(message)
    sent = bot.send_message(
        message.chat.id, _fj_text(),
        reply_markup=_fj_menu_markup(), parse_mode="HTML"
    )
    _state__admin_broadcast[message.chat.id] = {"flow": "fj", "msg_id": sent.message_id}
    cc.track(message.chat.id, sent.message_id, "admin_menu")


@bot.callback_query_handler(func=lambda c: c.data == "fj_menu")
@admin_only_call
def cb_fj_menu(call):
    if not _check_state(call, "fj"):
        return
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _fj_render(call.message.chat.id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "fj_toggle")
@admin_only_call
def cb_fj_toggle(call):
    if not _check_state(call, "fj"):
        return

    enabled = get_setting("force_join_enabled", "0")
    channel = get_setting("force_join_channel", "").strip()

    if enabled != "1" and not channel:
        bot.answer_callback_query(call.id, "⚠️ اول آیدی کانال رو تنظیم کن.", show_alert=True)
        return

    set_setting("force_join_enabled", "0" if enabled == "1" else "1")
    _fj_render(call.message.chat.id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "fj_set_channel")
@admin_only_call
def cb_fj_set_channel(call):
    if not _check_state(call, "fj"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "🆔 آیدی عددی یا یوزرنیم کانال رو بفرست.\n"
        "مثال: <code>@mychannel</code> یا <code>-1001234567890</code>",
        chat_id, call.message.message_id,
        reply_markup=_fj_back_markup(), parse_mode="HTML"
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _fj_channel_received)


def _fj_channel_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "fj":
        return
    set_setting("force_join_channel", message.text.strip())
    _fj_render(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == "fj_set_url")
@admin_only_call
def cb_fj_set_url(call):
    if not _check_state(call, "fj"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "🔗 لینک کانال رو بفرست (باید با http شروع بشه):",
        chat_id, call.message.message_id,
        reply_markup=_fj_back_markup()
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _fj_url_received)


def _fj_url_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "fj":
        return

    url = message.text.strip()
    if not url.startswith("http"):
        try:
            bot.edit_message_text(
                "⚠️ لینک معتبر نیست (باید با http شروع بشه). دوباره بفرست:",
                chat_id, st["msg_id"], reply_markup=_fj_back_markup()
            )
        except Exception:
            pass
        bot.register_next_step_handler_by_chat_id(chat_id, _fj_url_received)
        return

    set_setting("force_join_url", url)
    _fj_render(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == "fj_set_name")
@admin_only_call
def cb_fj_set_name(call):
    if not _check_state(call, "fj"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "✏️ متن دکمه‌ی عضویت رو بفرست (همونی که کاربر می‌بینه):",
        chat_id, call.message.message_id,
        reply_markup=_fj_back_markup()
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _fj_name_received)


def _fj_name_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "fj":
        return
    set_setting("force_join_button_text", message.text.strip())
    _fj_render(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == "fj_set_message")
@admin_only_call
def cb_fj_set_message(call):
    if not _check_state(call, "fj"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "📝 متنی که به کاربرِ غیرعضو نشون داده میشه رو بفرست.\n"
        "می‌تونی از تگ‌های HTML مثل &lt;b&gt; هم استفاده کنی.\n\n"
        "برای برگشتن به متن پیش‌فرضِ جذاب، فقط بنویس: -",
        chat_id, call.message.message_id,
        reply_markup=_fj_back_markup()
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _fj_message_received)


def _fj_message_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "fj":
        return
    text = message.text.strip()
    set_setting("force_join_message_text", "" if text == "-" else text)
    _fj_render(chat_id)


# ============================================================
# BROADCAST
#
# زنجیره‌ی مراحل:
#   1) متن پیام            -> بازگشت = منوی مدیریت
#   2) مدیریت/پیش‌نمایش    -> بازگشت = مرحله ۱ (ویرایش متن)
#   3) متن دکمه            -> بازگشت = مرحله ۲
#   4) نوع دکمه            -> بازگشت = مرحله ۳
#   5) مقدار دکمه (لینک/پارامتر) -> بازگشت = مرحله ۴
#   6) پیش‌نمایش نهایی     -> بازگشت = مرحله ۲
# ============================================================

def _bc_buttons_desc(rows):
    lines = []
    for i, row in enumerate(rows, 1):
        if not row:
            continue
        lines.append(f"ردیف {i}: " + " | ".join(b["text"] for b in row))
    return "\n".join(lines) if lines else "— (بدون دکمه)"


def _bc_users_count():
    users = db_execute("SELECT telegram_id FROM users WHERE is_blocked=0", fetchall=True)
    return len(users) if users else 0


# ---------- مرحله ۱: گرفتن متن پیام ----------

def _bc_ask_text(chat_id, message_id):
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("✨ استفاده از قالب آماده", callback_data="bc_template"))
    m.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_hub"))
    try:
        bot.edit_message_text(
            "✍️ <b>پیام جدید</b>\n\n"
            "متن رو بفرست، یا <b>عکس</b> رو با متن توی کپشنش.\n\n"
            "قالب‌بندی خود تلگرام حفظ می‌شه: متن رو انتخاب کن و «Bold» یا «Quote» بزن.",
            chat_id, message_id, reply_markup=m, parse_mode="HTML")
    except Exception:
        pass
    bot.register_next_step_handler_by_chat_id(chat_id, _bc_text_received)


BC_TEMPLATE = (
    "🔑 <b>VirangarVPN</b>\n\n"
    "<blockquote>🔐 خرید آسان و فعال‌سازی فوری\n"
    "💬 پشتیبانی و پاسخگویی\n"
    "🎁 قبل از خرید، رایگان تست کن</blockquote>\n\n"
    "<b>برای خرید و تست رایگان وارد ربات شو 👇</b>")


@bot.callback_query_handler(func=lambda c: c.data == "bc_template")
@admin_only_call
def cb_bc_template(call):
    st = _ensure_bc_state(call)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    st["text"], st["photo"] = BC_TEMPLATE, None
    st["rows"] = [[{"text": "🤖 ورود به ربات", "type": "start", "value": ""}]]
    _bc_render_manage(call.message.chat.id)
    bot.answer_callback_query(call.id, "برای عکس: «ویرایش» رو بزن و عکس بفرست")

def _bc_hub_markup():
    m = types.InlineKeyboardMarkup()
    m.row(types.InlineKeyboardButton("📝 نوشتن پیام جدید", callback_data="bc_new"))
    hist = _hist_load()
    if hist:
        m.row(types.InlineKeyboardButton(
            f"🗂 پیام‌های قبلی / حذف از همه ({len(hist)})", callback_data="bc_history"
        ))
    m.row(types.InlineKeyboardButton("🔙 بازگشت به منوی مدیریت", callback_data="bc_cancel"))
    return m


def _bc_render_hub(chat_id, message_id):
    try:
        bot.edit_message_text(
            "📢 <b>ارسال همگانی</b>\n\nچیکار می‌خوای بکنی؟",
            chat_id, message_id, reply_markup=_bc_hub_markup(), parse_mode="HTML"
        )
    except Exception:
        pass


@bot.message_handler(func=lambda m: m.text == "📢 ارسال همگانی")
@admin_only
def broadcast_entry(message):
    chat_id = message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _clean_before_flow(message)

    sent = bot.send_message(
        chat_id,
        "📢 <b>ارسال همگانی</b>\n\nچیکار می‌خوای بکنی؟",
        reply_markup=_bc_hub_markup(), parse_mode="HTML"
    )
    _state__admin_broadcast[chat_id] = {"flow": "bc", "msg_id": sent.message_id, "text": None, "rows": [[]]}
    cc.track(chat_id, sent.message_id, "admin_menu")


@bot.callback_query_handler(func=lambda c: c.data == "bc_hub")
@admin_only_call
def cb_bc_hub(call):
    _ensure_bc_state(call)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _bc_render_hub(call.message.chat.id, call.message.message_id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "bc_new")
@admin_only_call
def cb_bc_new(call):
    st = _ensure_bc_state(call)
    chat_id = call.message.chat.id
    st["text"], st["photo"] = None, None
    st["rows"] = [[]]
    _bc_ask_text(chat_id, call.message.message_id)
    bot.answer_callback_query(call.id)


def _bc_preview_of(text, length=35):
    text = html.unescape(re.sub("<[^>]+>", "", text or "")).strip().replace("\n", " ")
    return (text[:length] + "…") if len(text) > length else (text or "—")

@bot.callback_query_handler(func=lambda c: c.data == "bc_history")
@admin_only_call
def cb_bc_history(call):
    _ensure_bc_state(call)
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)

    hist = _hist_load()
    if not hist:
        bot.answer_callback_query(call.id, "چیزی برای نمایش نیست.", show_alert=True)
        return

    m = types.InlineKeyboardMarkup()
    for rec in sorted(hist, key=lambda r: r.get("id", 0), reverse=True):
        mark = "✅" if rec.get("deleted") else "🕒"
        label = f"{mark} {rec.get('ts', '')} · {_bc_preview_of(rec.get('text'), 22)} ({rec.get('sent', 0)})"
        m.row(types.InlineKeyboardButton(label, callback_data=f"bc_hist_view:{rec['id']}"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_hub"))

    try:
        bot.edit_message_text(
            "🗂 <b>پیام‌های همگانی قبلی</b>\n\n🕒 = فعال  |  ✅ = حذف شده\nهر کدوم رو بزنی می‌تونی از همه حذفش کنی.",
            chat_id, call.message.message_id, reply_markup=m, parse_mode="HTML"
        )
    except Exception:
        pass

    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("bc_hist_view:"))
@admin_only_call
def cb_bc_hist_view(call):
    _ensure_bc_state(call)
    bcid = int(call.data.split(":", 1)[1])
    rec = _hist_get(bcid)

    if not rec:
        bot.answer_callback_query(call.id, "⛔ این پیام دیگه در دسترس نیست.", show_alert=True)
        return

    _bc_render_broadcast_item(call.message.chat.id, call.message.message_id, bcid, rec)
    bot.answer_callback_query(call.id)


def _bc_text_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    if not st or st.get("flow") != "bc":
        _safe_delete(message)
        return
    if message.photo:
        st["photo"] = message.photo[-1].file_id
        text = message.html_caption or st.get("text") or ""
    elif message.text and message.text[0] not in "/":
        text = message.html_text
    else:
        bot.register_next_step_handler_by_chat_id(chat_id, _bc_text_received)
        return
    _safe_delete(message)
    if st.get("photo") and len(re.sub("<[^>]+>", "", text)) > 1024:
        bot.send_message(chat_id, "❌ متن زیر عکس طولانیه (حداکثر ۱۰۲۴ حرف). دوباره بفرست.")
        st["photo"] = None
        bot.register_next_step_handler_by_chat_id(chat_id, _bc_text_received)
        return
    if text and "<blockquote" not in text:
        text = f"<blockquote>{text}</blockquote>"   # کپشن همیشه داخل کادر
    st["text"] = text
    _bc_render_manage(chat_id)

@bot.callback_query_handler(func=lambda c: c.data == "bc_edit_text")
@admin_only_call
def cb_bc_edit_text(call):
    _ensure_bc_state(call)
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _bc_ask_text(chat_id, call.message.message_id)
    bot.answer_callback_query(call.id)


# ---------- مرحله ۲: مدیریت متن/دکمه‌ها ----------

def _bc_render_manage(chat_id):
    st = _state__admin_broadcast.get(chat_id)
    if not st:
        return

    count = _bc_users_count()

    text = (
        "🚀 <b>ساخت پیام همگانی</b>\n\n"
        f"{'🖼 (با عکس)' + chr(10) if st.get('photo') else ''}{st['text'] or ''}\n\n"
        f"🔘 دکمه‌ها:\n{_bc_buttons_desc(st['rows'])}\n\n"
        f"👥 گیرنده‌ها در حال حاضر: {count} نفر"
    )

    m = types.InlineKeyboardMarkup()
    m.row(types.InlineKeyboardButton("➕ افزودن دکمه (همین ردیف)", callback_data="bc_add"))
    if any(st["rows"]):
        m.row(types.InlineKeyboardButton("⬇️ افزودن دکمه در ردیف جدید", callback_data="bc_add_newrow"))
    m.row(types.InlineKeyboardButton("👁 پیش‌نمایش نهایی و ارسال", callback_data="bc_preview"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت (ویرایش متن پیام)", callback_data="bc_edit_text"))

    try:
        bot.edit_message_text(text, chat_id, st["msg_id"], reply_markup=m, parse_mode="HTML")
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data == "bc_manage")
@admin_only_call
def cb_bc_manage(call):
    if not _check_state(call, "bc"):
        return
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _bc_render_manage(call.message.chat.id)
    bot.answer_callback_query(call.id)


# ---------- مرحله ۳: متن دکمه ----------

def _bc_ask_label(chat_id, message_id):
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_manage"))
    try:
        bot.edit_message_text(
            "✏️ متن دکمه رو بفرست:",
            chat_id, message_id, reply_markup=m
        )
    except Exception:
        pass
    bot.register_next_step_handler_by_chat_id(chat_id, _bc_label_received)


@bot.callback_query_handler(func=lambda c: c.data in ("bc_add", "bc_add_newrow"))
@admin_only_call
def cb_bc_add(call):
    if not _check_state(call, "bc"):
        return

    chat_id = call.message.chat.id
    st = _state__admin_broadcast[chat_id]

    if call.data == "bc_add_newrow":
        st["rows"].append([])
    elif not st["rows"]:
        st["rows"] = [[]]

    _bc_ask_label(chat_id, call.message.message_id)
    bot.answer_callback_query(call.id)


def _bc_label_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "bc":
        return

    st["_tmp_label"] = message.text.strip()[:60]
    _bc_show_type_menu(chat_id, st["msg_id"])


# ---------- مرحله ۴: نوع دکمه ----------

def _bc_show_type_menu(chat_id, message_id):
    m = types.InlineKeyboardMarkup()
    m.row(types.InlineKeyboardButton("🔗 لینک", callback_data="bc_type_url"))
    m.row(types.InlineKeyboardButton("🚀 استارت ربات", callback_data="bc_type_start"))
    m.row(types.InlineKeyboardButton("🧭 میان‌بر به بخش ربات (مثلاً خرید VPN)", callback_data="bc_type_menu"))
    m.row(types.InlineKeyboardButton("✅ چک عضویت کانال", callback_data="bc_type_check"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_back_to_label"))
    try:
        bot.edit_message_text("نوع دکمه رو انتخاب کن:", chat_id, message_id, reply_markup=m)
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data == "bc_back_to_label")
@admin_only_call
def cb_bc_back_to_label(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _bc_ask_label(chat_id, call.message.message_id)
    bot.answer_callback_query(call.id)


# ---------- مرحله ۵: مقدار دکمه ----------

def _bc_value_back_markup():
    m = types.InlineKeyboardMarkup()
    m.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_back_to_type"))
    return m


@bot.callback_query_handler(func=lambda c: c.data == "bc_back_to_type")
@admin_only_call
def cb_bc_back_to_type(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    bot.clear_step_handler_by_chat_id(chat_id)
    _bc_show_type_menu(chat_id, call.message.message_id)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data == "bc_type_url")
@admin_only_call
def cb_bc_type_url(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "🔗 لینک (URL) دکمه رو بفرست:",
        chat_id, call.message.message_id,
        reply_markup=_bc_value_back_markup()
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _bc_url_received)


def _bc_url_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "bc":
        return

    url = message.text.strip()
    if not url.startswith("http"):
        try:
            bot.edit_message_text(
                "⚠️ لینک معتبر نیست (باید با http شروع بشه). دوباره بفرست:",
                chat_id, st["msg_id"], reply_markup=_bc_value_back_markup()
            )
        except Exception:
            pass
        bot.register_next_step_handler_by_chat_id(chat_id, _bc_url_received)
        return

    st["rows"][-1].append({
        "text": st.pop("_tmp_label", "دکمه"),
        "type": "url",
        "value": url
    })
    _bc_render_manage(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == "bc_type_start")
@admin_only_call
def cb_bc_type_start(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    bot.edit_message_text(
        "🚀 اگه می‌خوای دکمه با پارامتر خاص (دیپ‌لینک) باز بشه، پارامتر رو بفرست.\n"
        "اگه نمی‌خوای، فقط بنویس: -\n"
        "(بدون پارامتر، دکمه مستقیم همون /start رو تو همون چت اجرا می‌کنه)",
        chat_id, call.message.message_id,
        reply_markup=_bc_value_back_markup()
    )
    bot.answer_callback_query(call.id)
    bot.register_next_step_handler_by_chat_id(chat_id, _bc_start_received)


def _bc_start_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    _safe_delete(message)
    if not st or st.get("flow") != "bc":
        return

    param = message.text.strip()
    param = "" if param == "-" else param

    st["rows"][-1].append({
        "text": st.pop("_tmp_label", "دکمه"),
        "type": "start",
        "value": param
    })
    _bc_render_manage(chat_id)


@bot.callback_query_handler(func=lambda c: c.data == "bc_type_menu")
@admin_only_call
def cb_bc_type_menu(call):
    if not _check_state(call, "bc"):
        return
    m = types.InlineKeyboardMarkup()
    for idx, label in enumerate(MENU_SHORTCUTS):
        m.row(types.InlineKeyboardButton(label, callback_data=f"bc_menu_pick:{idx}"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_back_to_type"))
    try:
        bot.edit_message_text(
            "🧭 کاربر با زدن این دکمه مستقیم وارد کدوم بخش بشه؟",
            call.message.chat.id, call.message.message_id, reply_markup=m
        )
    except Exception:
        pass
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("bc_menu_pick:"))
@admin_only_call
def cb_bc_menu_pick(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    st = _state__admin_broadcast[chat_id]

    try:
        idx = int(call.data.split(":", 1)[1])
        MENU_SHORTCUTS[idx]
    except Exception:
        bot.answer_callback_query(call.id, "⛔ گزینه نامعتبر", show_alert=True)
        return

    st["rows"][-1].append({
        "text": st.pop("_tmp_label", "دکمه"),
        "type": "menu",
        "value": idx
    })
    _bc_render_manage(chat_id)
    bot.answer_callback_query(call.id, "✅ اضافه شد")


@bot.callback_query_handler(func=lambda c: c.data == "bc_type_check")
@admin_only_call
def cb_bc_type_check(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    st = _state__admin_broadcast[chat_id]

    st["rows"][-1].append({
        "text": st.pop("_tmp_label", "دکمه"),
        "type": "check_join",
        "value": "check_join"
    })
    _bc_render_manage(chat_id)
    bot.answer_callback_query(call.id, "✅ اضافه شد")


def _bc_send(target, st, markup):
    if st.get("photo"):
        return bot.send_photo(target, st["photo"], caption=st["text"], reply_markup=markup, parse_mode="HTML")
    return bot.send_message(target, st["text"], reply_markup=markup, parse_mode="HTML",
                            disable_web_page_preview=True)


def _bc_channel_markup(rows):
    """تو کانال فقط دکمه‌ی لینک کار می‌کنه؛ بقیه می‌رن داخل ربات."""
    home = f"https://t.me/{_get_bot_username()}"
    color = get_setting("promo_button_color", "success")
    m = types.InlineKeyboardMarkup()
    for row in rows:
        if row:
            m.row(*[_ibtn(b["text"], color, url=b["value"] if b["type"] == "url" else
                          home + (f"?start={b['value']}" if b["type"] == "start" and b["value"] else ""))
                    for b in row])
    return m


def _bc_build_user_markup(rows):
    rows = [r for r in rows if r]
    if not rows:
        return None

    username = _get_bot_username()
    m = types.InlineKeyboardMarkup()

    for row in rows:
        btns = []
        for b in row:
            if b["type"] == "url":
                btns.append(_ibtn(b["text"], get_setting("promo_button_color", "success"), url=b["value"]))
            elif b["type"] == "start":
                if b["value"] and username:
                    # دیپ‌لینک با پارامتر: ربات با /start <param> باز میشه
                    url = f"https://t.me/{username}?start={b['value']}"
                    btns.append(_ibtn(b["text"], get_setting("promo_button_color", "success"), url=url))
                else:
                    # بدون پارامتر: همون /start رو مستقیم تو همون چت اجرا می‌کنه
                    btns.append(_ibtn(b["text"], get_setting("promo_button_color", "success"), callback_data="go_start"))
            elif b["type"] == "menu":
                btns.append(_ibtn(b["text"], get_setting("promo_button_color", "success"), callback_data=f"go_menu:{b['value']}"))
            elif b["type"] == "check_join":
                btns.append(_ibtn(b["text"], get_setting("promo_button_color", "success"), callback_data="check_join"))
        if btns:
            m.row(*btns)

    return m


# ---------- مرحله ۶: پیش‌نمایش نهایی ----------

@bot.callback_query_handler(func=lambda c: c.data == "bc_preview")
@admin_only_call
def cb_bc_preview(call):
    if not _check_state(call, "bc"):
        return
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    _bc_render_preview(call.message.chat.id)
    bot.answer_callback_query(call.id)


def _bc_render_preview(chat_id):
    st = _state__admin_broadcast.get(chat_id)
    if not st or not st.get("text") and not st.get("photo"):
        return
    cc.safe_delete(chat_id, st["msg_id"])
    if st.get("sample"):
        cc.safe_delete(chat_id, st["sample"])
    st["sample"] = _bc_send(chat_id, st, _bc_build_user_markup(st["rows"])).message_id

    channel = get_setting("promo_channel", "")
    count = _bc_users_count()
    m = types.InlineKeyboardMarkup()
    m.row(types.InlineKeyboardButton(f"👥 ارسال به کاربران ({count})", callback_data="bc_confirm"))
    m.row(types.InlineKeyboardButton(f"📣 ارسال به کانال {channel}", callback_data="bc_channel"))
    current = get_setting("promo_button_color", "success")
    m.row(*[types.InlineKeyboardButton(("✅ " if key == current else "") + label,
                                       callback_data=f"bc_color:{key}") for key, label in DC_COLORS.items()])
    photo_row = [types.InlineKeyboardButton("🖼 " + ("تغییر عکس" if st.get("photo") else "گذاشتن عکس"),
                                            callback_data="bc_photo")]
    if st.get("photo"):
        photo_row.append(types.InlineKeyboardButton("🗑 حذف عکس", callback_data="bc_nophoto"))
    m.row(*photo_row)
    m.row(types.InlineKeyboardButton("✍️ تغییر کپشن", callback_data="bc_edit_text"),
          types.InlineKeyboardButton("✏️ تغییر کانال", callback_data="bc_chset"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_manage"),
          types.InlineKeyboardButton("🏠 منوی اصلی", callback_data="bc_cancel"))
    st["msg_id"] = bot.send_message(
        chat_id, f"👆 <b>پیش‌نمایش</b>\nزمان تقریبی ارسال: {_fmt_duration(count * 0.04)}",
        reply_markup=m, parse_mode="HTML").message_id


def _bc_photo_received(message):
    chat_id = message.chat.id
    st = _state__admin_broadcast.get(chat_id)
    if not st or st.get("flow") != "bc" or not message.photo:
        bot.send_message(chat_id, "❌ عکسی نیومد. دوباره «گذاشتن عکس» رو بزن.")
        return
    if len(re.sub("<[^>]+>", "", st.get("text") or "")) > 1024:
        bot.send_message(chat_id, "❌ کپشن برای عکس طولانیه؛ اول کوتاهش کن.")
        return
    st["photo"] = message.photo[-1].file_id
    _safe_delete(message)
    _bc_render_preview(chat_id)


def _bc_channel_received(message):
    chat_id = message.chat.id
    text = (message.text or "").strip()
    _safe_delete(message)
    if text and not text.startswith("/"):
        set_setting("promo_channel",
                    text if text.startswith(("@", "-100")) else "@" + text.split("/")[-1])
        _bc_render_preview(chat_id)


@bot.callback_query_handler(func=lambda c: c.data in ("bc_channel", "bc_chset", "bc_photo", "bc_nophoto")
                            or c.data.startswith("bc_color:"))
@admin_only_call
def cb_bc_channel(call):
    if not _check_state(call, "bc"):
        return
    chat_id = call.message.chat.id
    st = _state__admin_broadcast[chat_id]
    bot.answer_callback_query(call.id)
    bot.clear_step_handler_by_chat_id(chat_id)
    if call.data.startswith("bc_color:"):
        set_setting("promo_button_color", call.data.split(":", 1)[1])
        _bc_render_preview(chat_id)
    elif call.data == "bc_nophoto":
        st["photo"] = None
        _bc_render_preview(chat_id)
    elif call.data == "bc_photo":
        bot.send_message(chat_id, "🖼 عکس رو بفرست:")
        bot.register_next_step_handler_by_chat_id(chat_id, _bc_photo_received)
    elif call.data == "bc_chset" or not get_setting("promo_channel", ""):
        bot.send_message(chat_id, "📣 آیدی کانال رو بفرست (مثلاً @mychannel). ربات باید ادمین کانال باشه.")
        bot.register_next_step_handler_by_chat_id(chat_id, _bc_channel_received)
    else:
        try:
            _bc_send(get_setting("promo_channel", ""), st, _bc_channel_markup(st["rows"]))
            bot.send_message(chat_id, "✅ تو کانال ارسال شد.")
        except Exception as e:
            bot.send_message(chat_id, f"❌ ارسال نشد. ربات ادمین کانال هست؟\n{str(e)[:150]}", parse_mode="")

def _bc_render_broadcast_item(chat_id, message_id, bcid, rec, just_sent=False):
    remaining = len(rec.get("recipients") or [])
    deleted = rec.get("deleted")

    m = types.InlineKeyboardMarkup()
    if remaining and not deleted:
        m.row(types.InlineKeyboardButton("🗑 حذف این پیام از همه", callback_data=f"bc_del_ask:{bcid}"))
    if just_sent:
        m.row(types.InlineKeyboardButton("🔙 بازگشت به منوی مدیریت", callback_data="bc_cancel"))
    else:
        m.row(types.InlineKeyboardButton("🔙 بازگشت", callback_data="bc_history"))

    title = "✅ <b>ارسال انجام شد</b>" if just_sent else f"📨 <b>پیام همگانی #{bcid}</b>"
    status = "✅ از همه حذف شده" if deleted else f"🕒 فعال | قابل حذف برای {remaining} نفر"

    try:
        bot.edit_message_text(
            f"{title}\n\n"
            f"{rec.get('text') or ''}\n\n"
            f"📅 {rec.get('ts', '')}\n"
            f"موفق: {rec.get('sent', 0)} | ناموفق: {rec.get('failed', 0)}\n"
            f"{status}",
            chat_id, message_id, reply_markup=m, parse_mode="HTML"
        )
    except Exception:
        pass


@bot.callback_query_handler(func=lambda c: c.data == "bc_confirm")
@admin_only_call
def cb_bc_confirm(call):
    if not _check_state(call, "bc"):
        return

    chat_id = call.message.chat.id
    st = _state__admin_broadcast[chat_id]
    bot.answer_callback_query(call.id, "⏳ در حال ارسال...")

    users = db_execute("SELECT telegram_id FROM users WHERE is_blocked=0", fetchall=True)
    user_markup = _bc_build_user_markup(st["rows"])

    sent = 0
    failed = 0
    recipients = []

    for user in users:
        try:
            msg = _bc_send(user["telegram_id"], st, user_markup)
            recipients.append((user["telegram_id"], msg.message_id))
            sent += 1
            time.sleep(0.04)
        except Exception:
            failed += 1

    bcid = _hist_add(st["text"], recipients, sent, failed)
    _bc_render_broadcast_item(chat_id, st["msg_id"], bcid, _hist_get(bcid), just_sent=True)

    st["text"], st["photo"], st["sample"] = None, None, None
    st["rows"] = [[]]
    bot.clear_step_handler_by_chat_id(chat_id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("bc_del_ask:"))
@admin_only_call
def cb_bc_del_ask(call):
    bcid = int(call.data.split(":", 1)[1])
    rec = _hist_get(bcid)

    if not rec or rec.get("deleted") or not rec.get("recipients"):
        bot.answer_callback_query(call.id, "⛔ این پیام قبلاً حذف شده یا در دسترس نیست.", show_alert=True)
        return

    m = types.InlineKeyboardMarkup()
    m.row(
        types.InlineKeyboardButton("✅ بله، حذف کن", callback_data=f"bc_del_go:{bcid}"),
        types.InlineKeyboardButton("❌ نه", callback_data=f"bc_del_no:{bcid}")
    )

    try:
        bot.edit_message_text(
            f"⚠️ مطمئنی می‌خوای این پیام رو از چت {len(rec['recipients'])} نفری که "
            "براشون رفته حذف کنی؟\n\nاین عمل قابل بازگشت نیست.\n"
            "(تلگرام فقط تا حدود ۴۸ ساعت بعد از ارسال اجازه‌ی حذف میده)",
            call.message.chat.id, call.message.message_id, reply_markup=m
        )
    except Exception:
        pass

    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("bc_del_no:"))
@admin_only_call
def cb_bc_del_no(call):
    bcid = int(call.data.split(":", 1)[1])
    rec = _hist_get(bcid)

    if not rec:
        bot.answer_callback_query(call.id, "⛔ این پیام دیگه در دسترس نیست.", show_alert=True)
        return

    _bc_render_broadcast_item(call.message.chat.id, call.message.message_id, bcid, rec)
    bot.answer_callback_query(call.id)


@bot.callback_query_handler(func=lambda c: c.data.startswith("bc_del_go:"))
@admin_only_call
def cb_bc_del_go(call):
    bcid = int(call.data.split(":", 1)[1])
    rec = _hist_get(bcid)
    chat_id = call.message.chat.id

    if not rec or rec.get("deleted") or not rec.get("recipients"):
        bot.answer_callback_query(call.id, "⛔ این پیام دیگه در دسترس نیست.", show_alert=True)
        return

    bot.answer_callback_query(call.id, "⏳ در حال حذف...")

    deleted = 0
    left = []

    for uid, mid in rec["recipients"]:
        try:
            bot.delete_message(uid, mid)
            deleted += 1
            time.sleep(0.03)
        except Exception:
            left.append([uid, mid])

    # اونایی که حذف نشدن نگه داشته میشن تا بشه دوباره تلاش کرد
    _hist_update(bcid, recipients=left, deleted=(not left))

    m = types.InlineKeyboardMarkup()
    if left:
        m.row(types.InlineKeyboardButton("🔁 تلاش دوباره برای باقی‌مونده‌ها", callback_data=f"bc_del_ask:{bcid}"))
    m.row(types.InlineKeyboardButton("🔙 بازگشت به فهرست", callback_data="bc_history"))

    try:
        bot.edit_message_text(
            f"🗑 <b>حذف انجام شد</b>\n\nحذف‌شده: {deleted}\nحذف‌نشده: {len(left)}\n\n"
            "حذف‌نشده‌ها معمولاً کسایی‌ان که ربات رو بلاک کردن یا از ارسال بیشتر از ۴۸ ساعت گذشته.",
            chat_id, call.message.message_id, reply_markup=m, parse_mode="HTML"
        )
    except Exception:
        pass


# ==================== admin_tickets ====================
# ============================================================
# admin_tickets.py
# مشاهده لیست تیکت‌ها توسط ادمین
# ============================================================

from config import bot
from core import db_execute
from core import admin_only


@bot.message_handler(func=lambda m: m.text == "🎫 مدیریت تیکت‌ها")
@admin_only
def admin_tickets(message):
    tickets = db_execute("""
    SELECT tickets.*, users.telegram_id
    FROM tickets
    JOIN users ON users.id=tickets.user_id
    ORDER BY tickets.id DESC
    LIMIT 30
    """, fetchall=True)

    if not tickets:
        bot.send_message(message.chat.id, "📭 تیکتی وجود ندارد.")
        return

    lines = ["🎫 <b>آخرین تیکت‌ها</b>\n"]

    for ticket in tickets:
        lines.append(
            f"#{ticket['id']} | "
            f"{ticket['status']} | "
            f"{ticket['telegram_id']}\n"
            f"{ticket['subject']}\n"
        )

    bot.send_message(message.chat.id, "\n".join(lines))


# ==================== admin_user_menu ====================
# ============================================================
# admin_user_menu.py
# سوییچ مستقیم ادمین به منوی کاربر (بدون اجرای دوباره‌ی /start)
# ============================================================

from config import bot
from core import admin_only
from core import user_keyboard
from core import is_superadmin


@bot.message_handler(func=lambda m: m.text == "🏠 منوی کاربر")
@admin_only
def admin_switch_to_user_menu(message):
    bot.send_message(
        message.chat.id,
        "🏠 وارد منوی کاربر شدید.",
        reply_markup=user_keyboard(
            is_super_admin=is_superadmin(message.from_user.id)
        )
    )


# ==================== user_admin_menu ====================
from config import bot
from core import super_admin_only
from core import admin_keyboard


@bot.message_handler(func=lambda m: m.text == "👑 پنل سوپر ادمین")
@super_admin_only
def user_switch_to_admin_menu(message):
    bot.send_message(
        message.chat.id,
        "👑 وارد پنل سوپر ادمین شدید.",
        reply_markup=admin_keyboard()
    )
