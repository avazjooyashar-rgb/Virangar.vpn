# ==================== database ====================
# ============================================================
# database.py
# SQLite Database
# VirangarVPN
# ============================================================

import sqlite3
import threading
from datetime import datetime

from config import DB_PATH, SUPER_ADMIN_ID


# ============================================================
# DATABASE LOCK
# ============================================================

DB_LOCK = threading.Lock()


# ============================================================
# CONNECTION
# ============================================================

def connect():
    db = sqlite3.connect(
        DB_PATH,
        timeout=30,
        check_same_thread=False
    )

    db.row_factory = sqlite3.Row

    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA foreign_keys=ON")

    return db


# ============================================================
# TIME
# ============================================================

def now():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# GENERIC DATABASE EXECUTOR
# ============================================================

def db_execute(
    sql,
    params=(),
    fetchone=False,
    fetchall=False,
    commit=True
):
    with DB_LOCK:

        db = connect()

        try:

            cur = db.cursor()

            cur.execute(sql, params)

            result = None

            if fetchone:
                result = cur.fetchone()

            elif fetchall:
                result = cur.fetchall()

            if commit:
                db.commit()

            return result

        finally:
            db.close()


# ============================================================
# DATABASE INITIALIZATION
# ============================================================

def init_db():

    with DB_LOCK:

        db = connect()
        cur = db.cursor()

        # ====================================================
        # USERS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER UNIQUE NOT NULL,
            username TEXT,
            first_name TEXT,
            balance INTEGER DEFAULT 0,
            is_blocked INTEGER DEFAULT 0,
            is_reseller INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        )
        """)

        # ====================================================
        # ADMINS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS admins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER UNIQUE NOT NULL,
            role TEXT DEFAULT 'admin',
            is_active INTEGER DEFAULT 1,
            created_at TEXT
        )
        """)

        # ====================================================
        # PANELS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS panels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            url TEXT NOT NULL,
            username TEXT,
            password TEXT,
            api_token TEXT,
            active INTEGER DEFAULT 1,
            status TEXT DEFAULT 'unknown',
            capacity INTEGER DEFAULT 0,
            assigned_sales INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        )
        """)

        # ====================================================
        # PLANS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT DEFAULT '',
            price INTEGER NOT NULL,
            volume INTEGER NOT NULL,
            duration INTEGER NOT NULL,
            devices INTEGER DEFAULT 1,
            reseller_price INTEGER DEFAULT 0,
            location TEXT,
            panel_id INTEGER,
            active INTEGER DEFAULT 1,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT,
            FOREIGN KEY(panel_id)
                REFERENCES panels(id)
                ON DELETE SET NULL
        )
        """)

        # ====================================================
        # PLANS MIGRATION
        # برای دیتابیس‌های قدیمی
        # ====================================================

        plan_columns = {
            row["name"]
            for row in cur.execute(
                "PRAGMA table_info(plans)"
            ).fetchall()
        }

        if "description" not in plan_columns:

            cur.execute("""
            ALTER TABLE plans
            ADD COLUMN description TEXT DEFAULT ''
            """)

        # ====================================================
        # VOLUME PACKAGES
        # بسته‌های افزایش حجم — هر بسته: نام + حجم + قیمت دلخواه
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS volume_packages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            volume INTEGER NOT NULL,
            price INTEGER NOT NULL,
            active INTEGER DEFAULT 1,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT
        )
        """)

        # ====================================================
        # SERVICES
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan_id INTEGER,
            panel_id INTEGER,
            username TEXT,
            config TEXT,
            qr TEXT,
            volume INTEGER DEFAULT 0,
            used_volume INTEGER DEFAULT 0,
            duration INTEGER DEFAULT 0,
            devices INTEGER DEFAULT 1,
            expires_at TEXT,
            status TEXT DEFAULT 'active',
            reseller_id INTEGER,
            created_at TEXT,
            updated_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id),

            FOREIGN KEY(plan_id)
                REFERENCES plans(id),

            FOREIGN KEY(panel_id)
                REFERENCES panels(id)
        )
        """)

        # ====================================================
        # SERVICES MIGRATION
        # برای پشتیبانی از سرویس‌های «نامحدودِ» زیرمجموعه‌ی نماینده
        # (مصرف قطره‌ای از استخر نماینده کم می‌شود، نه از خود سرویس)
        # ====================================================

        service_columns = {
            row["name"]
            for row in cur.execute(
                "PRAGMA table_info(services)"
            ).fetchall()
        }

        if "is_unlimited" not in service_columns:

            cur.execute("""
            ALTER TABLE services
            ADD COLUMN is_unlimited INTEGER DEFAULT 0
            """)

        # ====================================================
        # PAYMENTS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan_id INTEGER,
            amount INTEGER NOT NULL,
            method TEXT,
            receipt_file_id TEXT,
            receipt_type TEXT,
            custom_username TEXT,
            status TEXT DEFAULT 'pending',
            service_id INTEGER,
            created_at TEXT,
            updated_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id),

            FOREIGN KEY(plan_id)
                REFERENCES plans(id)
        )
        """)

        # ====================================================
        # PAYMENTS MIGRATION
        # برای دیتابیس‌های قدیمی که ستون‌های جدید رو ندارن
        # ====================================================

        payment_columns = {
            row["name"]
            for row in cur.execute(
                "PRAGMA table_info(payments)"
            ).fetchall()
        }

        if "custom_username" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN custom_username TEXT
            """)

        # نوع پرداخت: purchase (خرید جدید) / renew (تمدید) / increase (افزایش حجم)
        # / wallet (شارژ کیف پول) / reseller (شارژ استخر نمایندگی)
        if "type" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN type TEXT DEFAULT 'purchase'
            """)

        # سرویسی که این پرداخت (تمدید/افزایش حجم) روش اعمال می‌شود
        if "target_service_id" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN target_service_id INTEGER
            """)

        # مقدار گیگ اضافه‌شده در حالت افزایش حجم یا تمدید
        if "extra_volume" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN extra_volume INTEGER DEFAULT 0
            """)

        # تعداد روز اضافه‌شده در حالت تمدید
        if "extra_days" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN extra_days INTEGER DEFAULT 0
            """)

        # پلن نمایندگی‌ای که این پرداخت (type='reseller') برای شارژ
        # استخر نماینده مربوط بهشه — جدا از plan_id چون جدول متفاوتیه
        if "reseller_plan_id" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN reseller_plan_id INTEGER
            """)

        # مقدار واقعیِ گیگی که تو همین خرید گرفته شده (چون با تیرهای
        # حجمی/حجم دلخواه، دیگه یه عدد ثابت رو خودِ پلن نیست)
        if "reseller_volume_gb" not in payment_columns:

            cur.execute("""
            ALTER TABLE payments
            ADD COLUMN reseller_volume_gb REAL
            """)

        # ====================================================
        # TRANSACTIONS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            type TEXT,
            description TEXT,
            reference TEXT,
            created_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id)
        )
        """)

        # ====================================================
        # RESELLER PLANS
        # پلن‌هایی که ادمین برای خرید «استخر حجم نمایندگی» تعریف
        # می‌کند: نام + پنل مبدا + حجم (GB) + قیمت. بدون محدودیت
        # زمانی — duration دیگر استفاده نمی‌شود (برای سازگاری با
        # نسخه‌های قدیمی حذف نشده، فقط نادیده گرفته می‌شود).
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS reseller_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            price INTEGER NOT NULL,
            capacity INTEGER DEFAULT 0,
            duration INTEGER DEFAULT 30,
            active INTEGER DEFAULT 1,
            panel_id INTEGER,
            created_at TEXT,

            FOREIGN KEY(panel_id)
                REFERENCES panels(id)
                ON DELETE SET NULL
        )
        """)

        reseller_plan_columns = {
            row["name"]
            for row in cur.execute(
                "PRAGMA table_info(reseller_plans)"
            ).fetchall()
        }

        if "volume_gb" not in reseller_plan_columns:

            cur.execute("""
            ALTER TABLE reseller_plans
            ADD COLUMN volume_gb INTEGER DEFAULT 0
            """)

        # قیمت هر گیگ برای خرید «حجم دلخواه» (۰ یعنی این پلن حجم دلخواه نداره)
        if "price_per_gb" not in reseller_plan_columns:

            cur.execute("""
            ALTER TABLE reseller_plans
            ADD COLUMN price_per_gb INTEGER DEFAULT 0
            """)

        # حداقل مجاز برای خرید حجم دلخواه (مثلاً نذاره زیر ۳۰۰ گیگ بخره)
        if "custom_min_gb" not in reseller_plan_columns:

            cur.execute("""
            ALTER TABLE reseller_plans
            ADD COLUMN custom_min_gb INTEGER DEFAULT 300
            """)

        # ====================================================
        # RESELLER PLAN TIERS
        # گزینه‌های آماده‌ی حجم زیر هر پلن نمایندگی (مثلاً ۷۵۰ / ۱۰۰۰ /
        # ۲۰۰۰ گیگ، هرکدوم با قیمت خودش)، جدا از گزینه‌ی «حجم دلخواه»
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS reseller_plan_tiers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL,
            volume_gb INTEGER NOT NULL,
            price INTEGER NOT NULL,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT,

            FOREIGN KEY(plan_id)
                REFERENCES reseller_plans(id)
                ON DELETE CASCADE
        )
        """)

        # ====================================================
        # RESELLER PANELS
        # هر ردیف = «استخر حجمِ» یک نماینده در یک پنل مشخص.
        # با هر خرید تأییدشده‌ی جدید از همون پنل، balance جمع
        # می‌شود (نه جایگزین). با مصرف واقعیِ مشتری‌ها کم می‌شود.
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS reseller_panels (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            reseller_plan_id INTEGER,
            name TEXT,
            balance INTEGER DEFAULT 0,
            expires_at TEXT,
            active INTEGER DEFAULT 1,
            created_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id),

            FOREIGN KEY(reseller_plan_id)
                REFERENCES reseller_plans(id)
        )
        """)

        reseller_panel_columns = {
            row["name"]
            for row in cur.execute(
                "PRAGMA table_info(reseller_panels)"
            ).fetchall()
        }

        if "panel_id" not in reseller_panel_columns:

            cur.execute("""
            ALTER TABLE reseller_panels
            ADD COLUMN panel_id INTEGER
            """)

        if "total_purchased" not in reseller_panel_columns:

            cur.execute("""
            ALTER TABLE reseller_panels
            ADD COLUMN total_purchased INTEGER DEFAULT 0
            """)

        if "updated_at" not in reseller_panel_columns:

            cur.execute("""
            ALTER TABLE reseller_panels
            ADD COLUMN updated_at TEXT
            """)

        # ====================================================
        # RESELLER USAGE LOG
        # هر بار که مصرف یک مشتریِ نماینده از استخر کم می‌شود،
        # یک ردیف اینجا ثبت می‌شود (برای آمار و رهگیری/دیباگ).
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS reseller_usage_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            reseller_panel_id INTEGER NOT NULL,
            service_id INTEGER,
            amount_gb REAL NOT NULL,
            created_at TEXT,

            FOREIGN KEY(reseller_panel_id)
                REFERENCES reseller_panels(id),

            FOREIGN KEY(service_id)
                REFERENCES services(id)
        )
        """)

        # ====================================================
        # TICKETS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            subject TEXT,
            status TEXT DEFAULT 'open',
            created_at TEXT,
            updated_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id)
        )
        """)

        # ====================================================
        # TICKET MESSAGES
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS ticket_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER NOT NULL,
            sender_id INTEGER NOT NULL,
            message TEXT,
            created_at TEXT,

            FOREIGN KEY(ticket_id)
                REFERENCES tickets(id)
        )
        """)

        # ====================================================
        # LICENSES
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS licenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan_name TEXT,
            price INTEGER DEFAULT 0,
            license_key TEXT UNIQUE,
            expires_at TEXT,
            status TEXT DEFAULT 'active',
            created_at TEXT,

            FOREIGN KEY(user_id)
                REFERENCES users(id)
        )
        """)

        # ====================================================
        # SETTINGS
        # ====================================================

        cur.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
        """)

        # ====================================================
        # SUPER ADMIN
        # ====================================================

        if SUPER_ADMIN_ID:

            cur.execute("""
            INSERT OR IGNORE INTO admins
            (
                telegram_id,
                role,
                is_active,
                created_at
            )
            VALUES (?, 'superadmin', 1, ?)
            """, (
                SUPER_ADMIN_ID,
                now()
            ))

        # ====================================================
        # DEFAULT SETTINGS
        # ====================================================

        defaults = {

            # Force Join
            "force_join_enabled": "0",
            "force_join_channel": "",
            "force_join_url": "",

            # Payment
            "payment_mode": "manual",
            "manual_payment_enabled": "1",

            "card_number": "",
            "card_holder": "",

            # Online Gateway
            "online_payment_enabled": "0",
            "gateway_provider": "",
            "gateway_api_key": "",
            "gateway_merchant_id": "",

            # Trial
            "trial_enabled": "1",
            "trial_volume": "5",
            "trial_duration": "1",
            "trial_devices": "1",
            "trial_limit": "1",

            # Support
            "support_username": "",

            # Backup
            "backup_enabled": "1",
            "backup_interval_hours": "24",
            "backup_retention_days": "30",

            # Reseller billing (مصرف قطره‌ای)
            "reseller_check_interval_minutes": "15",
        }

        for key, value in defaults.items():

            cur.execute("""
            INSERT OR IGNORE INTO settings
            (key, value)
            VALUES (?, ?)
            """, (
                key,
                value
            ))

        # ====================================================
        # DEFAULT PLANS
        # ====================================================

        count = cur.execute(
            "SELECT COUNT(*) FROM plans"
        ).fetchone()[0]

        if count == 0:

            default_plans = [

                (
                    "1 ماهه 20GB",
                    "",
                    100000,
                    20,
                    30,
                    1,
                    0,
                    "",
                    None
                ),

                (
                    "1 ماهه 50GB",
                    "",
                    180000,
                    50,
                    30,
                    2,
                    0,
                    "",
                    None
                ),

                (
                    "2 ماهه 100GB",
                    "",
                    320000,
                    100,
                    60,
                    3,
                    0,
                    "",
                    None
                ),
            ]

            for plan in default_plans:

                cur.execute("""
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
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 0, ?)
                """, (
                    plan[0],
                    plan[1],
                    plan[2],
                    plan[3],
                    plan[4],
                    plan[5],
                    plan[6],
                    plan[7],
                    plan[8],
                    now()
                ))

        # ====================================================
        # COMMIT
        # ====================================================

        db.commit()
        db.close()


# ============================================================
# SETTINGS - GET
# ============================================================

def get_setting(key, default=""):

    row = db_execute(
        """
        SELECT value
        FROM settings
        WHERE key=?
        """,
        (key,),
        fetchone=True
    )

    if row:
        return row["value"]

    return default


# ============================================================
# SETTINGS - SET
# ============================================================

def set_setting(key, value):

    db_execute(
        """
        INSERT INTO settings
        (
            key,
            value
        )
        VALUES (?, ?)

        ON CONFLICT(key)
        DO UPDATE SET
            value=excluded.value
        """,
        (
            key,
            str(value)
        )
    )


# ============================================================
# DATABASE HEALTH CHECK
# ============================================================

def database_health():

    try:

        row = db_execute(
            "SELECT 1 AS ok",
            fetchone=True
        )

        return bool(row and row["ok"] == 1)

    except Exception:

        return False


# ==================== models ====================
# ============================================================
# models.py
# عملیات مربوط به کاربران و مدیران روی دیتابیس
# ============================================================

pass  # همین فایل


# ============================================================
# USERS
# ============================================================

def ensure_user(tg_user):
    existing = db_execute(
        "SELECT * FROM users WHERE telegram_id=?",
        (tg_user.id,),
        fetchone=True
    )

    if existing:
        db_execute("""
        UPDATE users
        SET username=?, first_name=?, updated_at=?
        WHERE telegram_id=?
        """, (
            tg_user.username or "",
            tg_user.first_name or "",
            now(),
            tg_user.id
        ))
        return existing

    db_execute("""
    INSERT INTO users
    (telegram_id, username, first_name, balance,
     is_blocked, is_reseller, created_at, updated_at)
    VALUES (?, ?, ?, 0, 0, 0, ?, ?)
    """, (
        tg_user.id,
        tg_user.username or "",
        tg_user.first_name or "",
        now(),
        now()
    ))

    return db_execute(
        "SELECT * FROM users WHERE telegram_id=?",
        (tg_user.id,),
        fetchone=True
    )


def get_user(tg_id):
    return db_execute(
        "SELECT * FROM users WHERE telegram_id=?",
        (tg_id,),
        fetchone=True
    )


def internal_user_id(tg_id):
    user = get_user(tg_id)
    return user["id"] if user else None


# ============================================================
# ADMINS
# ============================================================

def is_admin(tg_id):
    row = db_execute("""
    SELECT 1 FROM admins
    WHERE telegram_id=? AND is_active=1
    """, (tg_id,), fetchone=True)

    return bool(row)


def is_superadmin(tg_id):
    row = db_execute("""
    SELECT 1 FROM admins
    WHERE telegram_id=? AND role='superadmin' AND is_active=1
    """, (tg_id,), fetchone=True)

    return bool(row)


# ==================== keyboards ====================
# ============================================================
# keyboards.py
# کیبوردهای Reply و Inline مشترک
# ============================================================

from telebot import types

pass  # همین فایل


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
    kb.row(_btn("🎟 کد تخفیف"), _btn("⚡️ تأیید خودکار"))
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


# ==================== decorators ====================
# ============================================================
# decorators.py
# دکوریتورهای کنترل دسترسی
# ============================================================

from functools import wraps

from config import bot
pass  # همین فایل


def admin_only(func):
    @wraps(func)
    def wrapper(message, *args, **kwargs):
        if not is_admin(message.from_user.id):
            bot.send_message(
                message.chat.id,
                "⛔ دسترسی غیرمجاز"
            )
            return
        return func(message, *args, **kwargs)

    return wrapper


def super_admin_only(func):
    @wraps(func)
    def wrapper(message, *args, **kwargs):
        if not is_superadmin(message.from_user.id):
            bot.send_message(
                message.chat.id,
                "⛔ دسترسی غیرمجاز"
            )
            return
        return func(message, *args, **kwargs)

    return wrapper


def admin_only_call(func):
    """
    نسخه‌ی مخصوص callback_query هندلرها (دکمه‌های inline).
    به جای send_message از answer_callback_query با alert استفاده می‌کند.
    """
    @wraps(func)
    def wrapper(call, *args, **kwargs):
        if not is_admin(call.from_user.id):
            bot.answer_callback_query(
                call.id,
                "⛔ دسترسی غیرمجاز",
                show_alert=True
            )
            return
        return func(call, *args, **kwargs)

    return wrapper


def super_admin_only_call(func):
    @wraps(func)
    def wrapper(call, *args, **kwargs):
        if not is_superadmin(call.from_user.id):
            bot.answer_callback_query(
                call.id,
                "⛔ دسترسی غیرمجاز",
                show_alert=True
            )
            return
        return func(call, *args, **kwargs)

    return wrapper


# ==================== chat_clean ====================
# ============================================================
# chat_clean.py
# ابزار تمیز نگه داشتن صفحه‌ی چت:
# فقط «مرحله‌ی فعلی» می‌مونه و پیام‌های قبلی پاک میشن.
#
# استفاده:
#   from chat_clean import show, drop, safe_delete, drop_screen
#
#   drop(message)                    -> پیام خود کاربر (مثلاً دکمه‌ی منو) رو پاک می‌کنه
#   show(chat_id, text, **kwargs)    -> پیام جدید می‌فرسته و «صفحه‌ی» قبلی همون چت رو پاک می‌کنه
#   drop_screen(chat_id)             -> صفحه‌ی فعلی رو پاک می‌کنه
#   safe_delete(chat_id, message_id) -> پاک کردن بی‌خطر یه پیام
#
# key: هر «نوع صفحه» یه کلید داره (پیش‌فرض "main") تا صفحه‌های
# مستقل همدیگه رو پاک نکنن (مثلاً منوی کاربر و منوی ادمین).
# ============================================================

import threading

from config import bot

_last = {}
_lock = threading.Lock()

# وقتی یه «صفحه‌ی» جدید با این کلید نمایش داده میشه، پیام‌های موقتِ وابسته‌ش هم پاک میشن
# (مثلاً پیام خطا کنار صفحه‌ی کاربر، یا عکس رسید کنار صفحه‌ی مدیر)
_LINKED = {
    "main": ["err"],
    "admin_menu": ["admin_receipt"],
}


def safe_delete(chat_id, message_id):
    try:
        bot.delete_message(chat_id, message_id)
    except Exception:
        pass


def delete_later(chat_id, message_id, delay=1.0):
    t = threading.Timer(delay, safe_delete, args=(chat_id, message_id))
    t.daemon = True
    t.start()


def get_screen(chat_id, key="main"):
    """آیدی پیامِ «صفحه‌ی فعلیِ» این کلید رو برمی‌گردونه (یا None)."""
    with _lock:
        return _last.get((chat_id, key))


def is_screen(chat_id, message_id, key="main"):
    """آیا این پیام همون «صفحه‌ی» فعلیِ ثبت‌شده‌ست؟ (یعنی پیام منو/مرحله‌ست، نه مثلاً کانفیگ)"""
    with _lock:
        return _last.get((chat_id, key)) == message_id


def drop(message):
    """پیام ورودی خود کاربر (مثل زدن دکمه‌ی منو) رو پاک می‌کنه."""
    safe_delete(message.chat.id, message.message_id)


def drop_screen(chat_id, key="main"):
    with _lock:
        old = _last.pop((chat_id, key), None)
    if old:
        safe_delete(chat_id, old)


def track(chat_id, message_id, key="main"):
    """پیامی که خودمون (بیرون از show) فرستادیم رو به‌عنوان «صفحه‌ی فعلی» ثبت می‌کنه."""
    with _lock:
        _last[(chat_id, key)] = message_id


def show(chat_id, text, key="main", **kwargs):
    """
    پیام جدید می‌فرسته و صفحه‌ی قبلیِ همین کلید رو پاک می‌کنه.
    برای سرعت بیشتر: اول پیام جدید فرستاده میشه (کاربر فوری جواب رو
    می‌بینه)، بعد پیام قبلی تو پس‌زمینه (بدون معطل کردن کاربر) پاک میشه.
    """
    with _lock:
        old = _last.get((chat_id, key))

    for linked in _LINKED.get(key, []):
        drop_screen(chat_id, linked)

    sent = bot.send_message(chat_id, text, **kwargs)

    with _lock:
        _last[(chat_id, key)] = sent.message_id

    if old and old != sent.message_id:
        t = threading.Timer(0, safe_delete, args=(chat_id, old))
        t.daemon = True
        t.start()

    return sent


# ==================== pasarguard_api ====================
# ============================================================
# pasarguard_api.py
# اتصال واقعی به پنل PasarGuard با استفاده از SDK رسمی
# پکیج پایتون: pip install pasarguard   (https://pypi.org/project/pasarguard/)
# ============================================================
import re
import time
import asyncio
import concurrent.futures
from datetime import datetime
from pasarguard import PasarguardAPI, Tools, UserCreate, UserModify, UserStatus

VERIFY_SSL = False   # بسیاری از پنل‌های خودمیزبان گواهی SSL خودامضا دارند
REQUEST_TIMEOUT = 15.0
HARD_TIMEOUT = 20.0  # سقف مطلق: مهم نیست SDK داخلی چه می‌کند، بعد از این مدت خطا برمی‌گردد

_executor = concurrent.futures.ThreadPoolExecutor(max_workers=8)


def _run_with_hard_timeout(async_func, *args, timeout=HARD_TIMEOUT):
    """
    asyncio.run را در یک ترد جدا اجرا می‌کند و حداکثر `timeout` ثانیه
    منتظر می‌ماند. اگر کتابخونه‌ی زیرین (به دلیل گواهی SSL خودامضا،
    فایروال، یا پورت بسته) بدون پاسخ گیر کند، این تابع به‌جای معطل
    ماندن ابدی ربات، بعد از سقف زمانی مشخص خطای واضح برمی‌گرداند.
    """
    def runner():
        return asyncio.run(async_func(*args))

    future = _executor.submit(runner)

    try:
        return future.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        return {
            "success": False,
            "error": (
                f"اتصال به پنل بیش از {int(timeout)} ثانیه طول کشید و لغو شد. "
                "معمولاً یعنی: آدرس/پورت اشتباه است، فایروال پورت را بسته، "
                "یا گواهی SSL پنل مشکل دارد."
            ),
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def _normalize_url(url):
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def _full_sub_url(panel, sub):
    """
    اگر پنل فقط مسیر نسبی ساب (مثل /sub/xxxx) برگردانده باشد
    (چون XRAY_SUBSCRIPTION_URL_PREFIX روی پنل تنظیم نشده)،
    آدرس پنل را جلوش می‌چسباند تا لینک کامل شود.
    اگر لینک از قبل کامل باشد، دست نمی‌خورد.
    """
    sub = (sub or "").strip()
    if not sub:
        return ""
    if sub.startswith(("http://", "https://")):
        return sub
    return _normalize_url(panel["url"]) + "/" + sub.lstrip("/")


def _panel_credentials_ok(panel):
    return bool(
        (panel.get("url") or "").strip()
        and (panel.get("username") or "").strip()
        and (panel.get("password") or "").strip()
    )


def _sanitize_username(raw):
    cleaned = re.sub(r"[^a-zA-Z0-9_]", "_", raw or "")
    cleaned = cleaned.strip("_")
    return cleaned or None


def _to_timestamp(value):
    """
    فیلد expire در نسخه‌های مختلف SDK پاسارگارد گاهی datetime و گاهی
    عدد timestamp برمی‌گردد. این تابع هر دو حالت را به int timestamp
    تبدیل می‌کند تا مقایسه و محاسبات ریاضی روی آن خطا ندهد.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return int(value.timestamp())
    if isinstance(value, (int, float)):
        return int(value)
    return None


def _disabled_status_value():
    """
    نام دقیق مقدار «غیرفعال» تو enum نسخه‌های مختلف SDK فرق داره
    (DISABLED رایج‌ترینه، بعضی نسخه‌ها LIMITED دارن). اینجا چندتا
    اسم رایج رو امتحان می‌کنیم تا هرکدوم موجود بود همونو برگردونیم.
    """
    for name in ("DISABLED", "LIMITED", "DISABLE"):
        value = getattr(UserStatus, name, None)
        if value is not None:
            return value
    return "disabled"


# ============================================================
# ASYNC CORE
# ============================================================
async def _test_panel_async(panel):
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )
        admin = await api.get_current_admin(token=token.access_token)
        return {
            "success": True,
            "error": "",
            "is_sudo": bool(getattr(admin, "is_sudo", False)),
            "admin_username": getattr(admin, "username", ""),
        }


async def _create_service_async(panel, telegram_user, plan, desired_username=None):
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )

        username = _sanitize_username(desired_username)
        if not username:
            username = Tools.random_username(
                prefix=f"tg{telegram_user['telegram_id']}"
            )

        user_create = UserCreate(
            username=username,
            data_limit=Tools.gb(float(plan["volume"])),
            expire=Tools.days(int(plan["duration"])),
            status=UserStatus.ACTIVE,
            note=(
                f"VirangarVPN | tg:{telegram_user['telegram_id']} | "
                f"plan:{plan.get('name', '---')}"
            ),
        )
        user = await api.create_user_in_all_groups(
            user_create,
            token=token.access_token,
        )
        return {
            "success": True,
            "error": "",
            "username": user.username,
            "config": _full_sub_url(panel, getattr(user, "subscription_url", "")),
            "qr": "",
        }


async def _create_unlimited_service_async(panel, note, desired_username=None):
    """
    ساخت یه سرویس «نامحدود» رو پنل (بدون سقف حجم، بدون تاریخ انقضا).
    مخصوص مشتری‌های زیرمجموعه‌ی نماینده: تنها محدودیتِ واقعی‌شون
    استخر حجم نماینده‌ست که تو ربات، جدا و دوره‌ای چک/کم می‌شه؛
    خودِ پنل هیچ سقفی رو این کاربر اعمال نمی‌کنه.
    نکته: data_limit=0 و expire=0 یعنی «نامحدود» — این‌ها عمداً از
    مسیر Tools.gb()/Tools.days() رد نمی‌شن چون اون‌ها همیشه یه مقدار
    مثبت واقعی می‌سازن، نه «صفر/نامحدود».
    """
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )

        username = _sanitize_username(desired_username)
        if not username:
            username = Tools.random_username(prefix="reseller")

        user_create = UserCreate(
            username=username,
            data_limit=0,
            expire=0,
            status=UserStatus.ACTIVE,
            note=note or "",
        )
        user = await api.create_user_in_all_groups(
            user_create,
            token=token.access_token,
        )
        return {
            "success": True,
            "error": "",
            "username": user.username,
            "config": _full_sub_url(panel, getattr(user, "subscription_url", "")),
            "qr": "",
        }


async def _get_user_usage_async(panel, username):
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )
        user = await api.get_user_by_username(
            username=username,
            token=token.access_token,
        )
        used_bytes = getattr(user, "used_traffic", 0) or 0
        data_limit_bytes = getattr(user, "data_limit", 0) or 0
        return {
            "success": True,
            "error": "",
            "used_gb": used_bytes / (1024 ** 3),
            "data_limit_gb": data_limit_bytes / (1024 ** 3) if data_limit_bytes else 0,
            "status": str(getattr(user, "status", "")),
        }


async def _apply_renewal_async(panel, username, add_volume_gb, add_days):
    """
    تمدید روی خود پنل: فقط سقف حجم (data_limit) و تاریخ انقضا بالا
    برده می‌شود. مصرف قبلی کاربر عمداً صفر نمی‌شود، چون هدف این است که
    باقیمانده‌ی جدید = باقیمانده‌ی قبلی + حجم پلن تمدید باشد.
    """
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )
        current = await api.get_user_by_username(username=username, token=token.access_token)

        current_limit_gb = (getattr(current, "data_limit", 0) or 0) / (1024 ** 3)
        new_limit_gb = current_limit_gb + float(add_volume_gb)

        current_expire_ts = _to_timestamp(getattr(current, "expire", None))
        now_ts = int(time.time())
        base_ts = current_expire_ts if (current_expire_ts and current_expire_ts > now_ts) else now_ts
        new_expire_ts = base_ts + int(add_days) * 86400

        modify = UserModify(
            data_limit=Tools.gb(new_limit_gb),
            expire=new_expire_ts,
            status=UserStatus.ACTIVE,
        )
        await api.modify_user_by_username(
            username=username,
            user=modify,
            token=token.access_token,
        )

        return {
            "success": True,
            "error": "",
            "data_limit_gb": new_limit_gb,
            "expire": new_expire_ts,
        }


async def _apply_volume_increase_async(panel, username, add_volume_gb):
    """
    افزایش حجم روی خود پنل، بدون تغییر تاریخ انقضا یا صفر کردن مصرف.
    """
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )
        current = await api.get_user_by_username(username=username, token=token.access_token)

        current_limit_gb = (getattr(current, "data_limit", 0) or 0) / (1024 ** 3)
        new_limit_gb = current_limit_gb + float(add_volume_gb)

        modify = UserModify(
            data_limit=Tools.gb(new_limit_gb),
        )
        await api.modify_user_by_username(
            username=username,
            user=modify,
            token=token.access_token,
        )
        return {
            "success": True,
            "error": "",
            "data_limit_gb": new_limit_gb,
        }


async def _set_status_async(panel, username, enabled):
    """
    فعال/غیرفعال کردن کاربر رو پنل، بدون دست‌زدن به حجم/تاریخ انقضا.
    برای: اتمام استخر نماینده (غیرفعال) یا شارژ دوباره (فعال).
    """
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )

        new_status = UserStatus.ACTIVE if enabled else _disabled_status_value()

        modify = UserModify(status=new_status)
        await api.modify_user_by_username(
            username=username,
            user=modify,
            token=token.access_token,
        )
        return {"success": True, "error": ""}


async def _username_exists_async(panel, username):
    """
    چک مستقیم با API پنل (بدون وابستگی به رفتار SDK):
    200 -> کاربر هست (exists=True)
    404 -> کاربر نیست (exists=False)
    هر چیز دیگه -> success=False
    """
    import httpx

    base_url = _normalize_url(panel["url"])
    async with httpx.AsyncClient(
        base_url=base_url, verify=VERIFY_SSL, timeout=REQUEST_TIMEOUT
    ) as client:
        # گرفتن توکن
        r = await client.post(
            "/api/admin/token",
            data={"username": panel["username"], "password": panel["password"]},
        )
        if r.status_code != 200:
            return {"success": False, "exists": False,
                    "error": f"login failed: {r.status_code}"}
        access = r.json().get("access_token")

        # چک کاربر
        r = await client.get(
            f"/api/user/{username}",
            headers={"Authorization": f"Bearer {access}"},
        )
        if r.status_code == 200:
            return {"success": True, "exists": True, "error": ""}
        if r.status_code == 404:
            return {"success": True, "exists": False, "error": ""}
        return {"success": False, "exists": False,
                "error": f"status {r.status_code}: {r.text[:200]}"}


async def _delete_service_async(panel, username):
    """
    حذف کامل کاربر از روی پنل.
    """
    base_url = _normalize_url(panel["url"])
    async with PasarguardAPI(
        base_url=base_url,
        verify=VERIFY_SSL,
        timeout=REQUEST_TIMEOUT,
    ) as api:
        token = await api.get_token(
            username=panel["username"],
            password=panel["password"],
        )

        delete_fn = (
            getattr(api, "remove_user_by_username", None)
            or getattr(api, "delete_user_by_username", None)
            or getattr(api, "remove_user", None)
            or getattr(api, "delete_user", None)
        )
        if not delete_fn:
            return {
                "success": False,
                "error": (
                    "متد حذف کاربر در SDK پیدا نشد. "
                    "برای پیدا کردن نام درست متد این دستور را اجرا کنید: "
                    "python3 -c \"from pasarguard import PasarguardAPI; "
                    "print([m for m in dir(PasarguardAPI) if 'user' in m.lower()])\""
                ),
            }

        await delete_fn(username=username, token=token.access_token)
        return {"success": True, "error": ""}


# ============================================================
# SYNC WRAPPERS (used by the rest of the bot)
# همه از _run_with_hard_timeout عبور می‌کنند تا اگر SDK داخلی به هر
# دلیلی (SSL خودامضا، پورت بسته، فایروال) گیر کند، ربات هیچ‌وقت
# بی‌نهایت منتظر نماند و حتماً بعد از HARD_TIMEOUT ثانیه جواب بدهد.
# ============================================================
def pasarguard_test_panel(panel):
    panel = dict(panel)
    if not _panel_credentials_ok(panel):
        return {"success": False, "error": "آدرس/یوزرنیم/پسورد پنل کامل نیست."}
    return _run_with_hard_timeout(_test_panel_async, panel)


def pasarguard_create_service(panel, telegram_user, plan, desired_username=None):
    panel = dict(panel)
    telegram_user = dict(telegram_user)
    plan = dict(plan)
    if not _panel_credentials_ok(panel):
        return {"success": False, "error": "اطلاعات اتصال پنل (URL/Username/Password) کامل نیست."}
    return _run_with_hard_timeout(_create_service_async, panel, telegram_user, plan, desired_username)


def pasarguard_create_unlimited_service(panel, note="", desired_username=None):
    panel = dict(panel)
    if not _panel_credentials_ok(panel):
        return {"success": False, "error": "اطلاعات اتصال پنل (URL/Username/Password) کامل نیست."}
    return _run_with_hard_timeout(_create_unlimited_service_async, panel, note, desired_username)


def pasarguard_get_user_usage(panel, username):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "error": "اطلاعات پنل یا نام کاربری ناقص است."}
    return _run_with_hard_timeout(_get_user_usage_async, panel, username)


def pasarguard_apply_renewal(panel, username, add_volume_gb, add_days):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "error": "اطلاعات پنل یا نام کاربری ناقص است."}
    return _run_with_hard_timeout(_apply_renewal_async, panel, username, add_volume_gb, add_days)


def pasarguard_apply_volume_increase(panel, username, add_volume_gb):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "error": "اطلاعات پنل یا نام کاربری ناقص است."}
    return _run_with_hard_timeout(_apply_volume_increase_async, panel, username, add_volume_gb)


def pasarguard_set_status(panel, username, enabled):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "error": "اطلاعات پنل یا نام کاربری ناقص است."}
    return _run_with_hard_timeout(_set_status_async, panel, username, enabled)


def pasarguard_username_exists(panel, username):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "exists": False, "error": "اطلاعات ناقص است."}
    return _run_with_hard_timeout(_username_exists_async, panel, username)


def pasarguard_delete_service(panel, username):
    panel = dict(panel)
    if not _panel_credentials_ok(panel) or not username:
        return {"success": False, "error": "اطلاعات پنل یا نام کاربری ناقص است."}
    return _run_with_hard_timeout(_delete_service_async, panel, username)


# ==================== services ====================
# ============================================================
# services.py
# ذخیره‌سازی سرویس در دیتابیس محلی پس از ساخت روی پنل
# ============================================================

from datetime import datetime, timedelta

pass  # همین فایل


def create_local_service(user, plan, panel, result):
    config = result.get("config", "")
    qr = result.get("qr", "")

    expires = (
        datetime.utcnow()
        + timedelta(days=int(plan["duration"]))
    ).strftime("%Y-%m-%d %H:%M:%S")

    username = result.get(
        "username",
        f"tg_{user['telegram_id']}"
    )

    db_execute("""
    INSERT INTO services
    (user_id, plan_id, panel_id,
     username, config, qr,
     volume, used_volume,
     duration, devices,
     expires_at, status,
     created_at, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, 'active', ?, ?)
    """, (
        user["id"],
        plan["id"],
        panel["id"],
        username,
        config,
        qr,
        plan["volume"],
        plan["duration"],
        plan["devices"],
        expires,
        now(),
        now()
    ))

    service = db_execute("""
    SELECT * FROM services
    WHERE user_id=?
    ORDER BY id DESC
    LIMIT 1
    """, (
        user["id"],
    ), fetchone=True)

    return service


# ==================== discount (کد تخفیف) ====================
db_execute("""CREATE TABLE IF NOT EXISTS discount_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT UNIQUE, percent INTEGER,
    expires_at TEXT, active INTEGER DEFAULT 1, created_at TEXT)""")
db_execute("""CREATE TABLE IF NOT EXISTS discount_uses (
    payment_id INTEGER PRIMARY KEY, code_id INTEGER, user_id INTEGER)""")

DC_STATE = {}
for _col in ("per_user INTEGER DEFAULT 1", "max_total INTEGER DEFAULT 0"):
    try:
        db_execute("ALTER TABLE discount_codes ADD COLUMN " + _col)
    except Exception:
        pass  # ستون از قبل هست
try:
    db_execute("ALTER TABLE discount_uses ADD COLUMN off INTEGER DEFAULT 0")
except Exception:
    pass  # ستون از قبل هست


def dc_off(payment_id):
    """تخفیف شارژ کیف پول (تومان). کاربر کمتر واریز می‌کنه ولی کامل شارژ می‌شه."""
    row = db_execute("SELECT off FROM discount_uses WHERE payment_id=?", (payment_id,), fetchone=True)
    return (row["off"] or 0) if row else 0


def dc_has_codes():
    return db_execute("SELECT COUNT(*) c FROM discount_codes WHERE active=1 AND expires_at>?",
                      (now(),), fetchone=True)["c"] > 0


def dc_find(code):
    return db_execute("SELECT * FROM discount_codes WHERE UPPER(code)=UPPER(?) AND active=1 AND expires_at>?",
                      (code, now()), fetchone=True)


def dc_used(code_id, telegram_id):
    """True یعنی سهم این کاربر یا ظرفیت کل کد تموم شده. رسید ردشده حساب نمی‌شه."""
    live = """ (p.status IN ('approved','pending') OR (p.status='awaiting' AND p.method='wallet'
               AND p.created_at>datetime('now','-20 minutes')))"""
    code = db_execute("SELECT per_user, max_total FROM discount_codes WHERE id=?", (code_id,), fetchone=True)
    mine = db_execute("SELECT COUNT(*) c FROM discount_uses d JOIN payments p ON p.id=d.payment_id "
                      "JOIN users u ON u.id=d.user_id WHERE d.code_id=? AND u.telegram_id=? AND" + live,
                      (code_id, telegram_id), fetchone=True)["c"]
    if mine >= (code["per_user"] or 1):
        return True
    if not code["max_total"]:
        return False
    total = db_execute("SELECT COUNT(*) c FROM discount_uses d JOIN payments p ON p.id=d.payment_id "
                       "WHERE d.code_id=? AND" + live, (code_id,), fetchone=True)["c"]
    return total >= code["max_total"]


def dc_ref(data):
    p = data.split(":", 2)
    return ("renew:" if p[0].startswith("renew") else "buy:") + ":".join(p[1:])


def dc_code_of(telegram_id):
    st = DC_STATE.get(telegram_id)
    code = st and st.get("code") and dc_find(st["code"])
    return code if code and not dc_used(code["id"], telegram_id) else None


def dc_price(call, price):
    st = DC_STATE.get(call.from_user.id)
    code = dc_code_of(call.from_user.id)
    if not code or st["ref"] != dc_ref(call.data):
        return price
    st["off"] = price * code["percent"] // 100
    return price - st["off"]


def dc_link(call, payment_id=None):
    st = DC_STATE.get(call.from_user.id)
    code = dc_code_of(call.from_user.id)
    if not code or st["ref"] != dc_ref(call.data):
        return
    user = get_user(call.from_user.id)
    if payment_id is None:
        payment_id = db_execute("SELECT id FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1",
                                (user["id"],), fetchone=True)["id"]
    db_execute("INSERT OR REPLACE INTO discount_uses (payment_id, code_id, user_id, off) VALUES (?,?,?,?)",
               (payment_id, code["id"], user["id"], st.get("off", 0)))
    DC_STATE.pop(call.from_user.id, None)


def _dc_kb(*rows):
    kb = types.InlineKeyboardMarkup()
    for text, data in rows:
        kb.add(types.InlineKeyboardButton(text, callback_data=data))
    return kb


DC_ASK = ("🎟 <b>کد تخفیف داری؟</b>\n\nکدت رو همین پایین بنویس و بفرست 👇\n"
          "اگه نداری، دکمه‌ی زیر رو بزن.")
DC_NO = ("خیر", "نه", "ندارم", "نه ندارم")

_dc_real_answer = bot.answer_callback_query


def _dc_answer(callback_query_id, text=None, show_alert=None, **kwargs):
    """وقتی کاربر کد رو تایپ کرده، callback واقعی نداریم؛ هشدارها پیام می‌شن."""
    cid = str(callback_query_id)
    if not cid.startswith("dcfake:"):
        return _dc_real_answer(callback_query_id, text=text, show_alert=show_alert, **kwargs)
    if text and show_alert:
        _, chat_id, message_id = cid.split(":")
        bot.edit_message_text(text, int(chat_id), int(message_id))


bot.answer_callback_query = _dc_answer


def _dc_prompt():
    kb = types.InlineKeyboardMarkup()
    kb.add(_ibtn("➡️ نه، ندارم", GREEN, callback_data="dc:go"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="dc:back"))
    return kb


def with_discount(func):
    """قبل از پرداخت می‌پرسه کد تخفیف داری یا نه."""
    def wrapper(call):
        uid = call.from_user.id
        st = DC_STATE.get(uid)
        if st and st.get("ready") and st["ref"] == dc_ref(call.data):
            return func(call)
        has_code = db_execute("SELECT COUNT(*) c FROM discount_codes WHERE active=1 AND expires_at>?",
                              (now(),), fetchone=True)["c"]
        if not has_code:
            DC_STATE.pop(uid, None)
            return func(call)
        DC_STATE[uid] = {"ref": dc_ref(call.data), "data": call.data, "func": func}
        bot.answer_callback_query(call.id)
        bot.clear_step_handler_by_chat_id(call.message.chat.id)
        bot.edit_message_text(DC_ASK, call.message.chat.id, call.message.message_id,
                              reply_markup=_dc_prompt(), parse_mode="HTML")
        DC_STATE[uid]["prompt"] = call.message.message_id
        bot.register_next_step_handler(call.message, _dc_receive)
    wrapper.__name__ = func.__name__
    return wrapper


def _dc_price_of(data):
    p = data.split(":", 2)
    if p[0].startswith("renew"):
        row = db_execute("SELECT p.price price FROM services s JOIN plans p ON p.id=s.plan_id WHERE s.id=?",
                         (int(p[1]),), fetchone=True)
    else:
        row = db_execute("SELECT price FROM plans WHERE id=?", (int(p[1]),), fetchone=True)
    return row["price"]


def _dc_receive(message):
    uid, chat_id = message.from_user.id, message.chat.id
    st = DC_STATE.get(uid)
    text = (message.text or "").strip()
    if not st:
        return
    # دکمه‌های منو و دستورها: از مرحله‌ی کد بیا بیرون
    if text.startswith("/") or (text and not text[0].isalnum()):
        DC_STATE.pop(uid, None)
        bot.process_new_messages([message])
        return

    note = None
    if text not in DC_NO:
        code = dc_find(text)
        if not code or dc_used(code["id"], uid):
            msg = bot.send_message(chat_id, "❌ این کد نامعتبر، منقضی یا قبلاً استفاده شده.\n"
                                   "دوباره بنویس، یا «نه، ندارم» رو بزن.", reply_markup=_dc_prompt())
            st["prompt"] = msg.message_id
            bot.register_next_step_handler(msg, _dc_receive)
            return
        st["code"] = code["code"]
        off = _dc_price_of(st["data"]) * code["percent"] // 100
        note = f"🎟 {code['percent']}٪ تخفیف خورد ({off:,} تومان کم شد)"

    safe_delete(chat_id, st["prompt"])
    safe_delete(chat_id, message.message_id)
    if note:
        bot.send_message(chat_id, note)
    holder = bot.send_message(chat_id, "⏳")
    call = types.CallbackQuery(id=f"dcfake:{chat_id}:{holder.message_id}", from_user=message.from_user,
                               data=st["data"], chat_instance="dc", json_string="", message=holder)
    st["ready"] = True
    st["func"](call)


@bot.callback_query_handler(func=lambda c: c.data in ("dc:go", "dc:back"))
def dc_callback(call):
    st = DC_STATE.get(call.from_user.id)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    if not st:
        bot.answer_callback_query(call.id, "منقضی شد؛ دوباره از اول شروع کن.", show_alert=True)
        return
    if call.data == "dc:back":
        DC_STATE.pop(call.from_user.id, None)
        p = st["data"].split(":", 2)
        call.data = f"service:{p[1]}" if p[0].startswith("renew") else "buy_back_home"
        bot.process_new_callback_query([call])
        return
    st.pop("code", None)
    st["ready"] = True
    call.data = st["data"]
    st["func"](call)   # خود تابع پرداخت callback رو جواب می‌ده


# ---------- پرسیدن کد برای فاکتورهایی که قیمتشون مشخصه (افزایش حجم، نمایندگی) ----------
DC_FLOW = {}


def dc_record(payment_id, code, telegram_id, off):
    if code:
        db_execute("INSERT OR REPLACE INTO discount_uses (payment_id, code_id, user_id, off) VALUES (?,?,?,?)",
                   (payment_id, code["id"], get_user(telegram_id)["id"], off))


def dc_ask_then(chat_id, telegram_id, message_id, price, back, cont):
    """کد رو می‌پرسه و بعد cont(تخفیف, کد, message_id) رو صدا می‌زنه."""
    if not dc_has_codes():
        cont(0, None, message_id)
        return
    DC_FLOW[telegram_id] = {"price": price, "back": back, "cont": cont}
    _flow_prompt(chat_id, telegram_id, message_id, DC_ASK)


def _flow_prompt(chat_id, telegram_id, message_id, text):
    kb = types.InlineKeyboardMarkup()
    kb.add(_ibtn("➡️ نه، ندارم", GREEN, callback_data="dcf:no"))
    kb.add(types.InlineKeyboardButton("🔙 بازگشت", callback_data="dcf:back"))
    try:
        bot.edit_message_text(text, chat_id, message_id, reply_markup=kb, parse_mode="HTML")
    except Exception:
        message_id = bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML").message_id
    DC_FLOW[telegram_id]["prompt"] = message_id
    bot.clear_step_handler_by_chat_id(chat_id)
    bot.register_next_step_handler_by_chat_id(chat_id, _flow_code)


def _flow_code(message):
    chat_id, uid = message.chat.id, message.from_user.id
    flow = DC_FLOW.get(uid)
    text = (message.text or "").strip()
    if not flow:
        return
    if text.startswith("/") or (text and not text[0].isalnum()):
        DC_FLOW.pop(uid, None)
        bot.process_new_messages([message])
        return
    safe_delete(chat_id, message.message_id)
    code, off = None, 0
    if text not in DC_NO:
        code = dc_find(text)
        if not code or dc_used(code["id"], uid):
            _flow_prompt(chat_id, uid, flow["prompt"],
                         "❌ این کد نامعتبر، منقضی یا قبلاً استفاده شده.\nدوباره بنویس، یا «نه، ندارم» رو بزن.")
            return
        off = flow["price"] * code["percent"] // 100
    DC_FLOW.pop(uid, None)
    flow["cont"](off, code, flow["prompt"])


@bot.callback_query_handler(func=lambda c: c.data in ("dcf:no", "dcf:back"))
def dc_flow_callback(call):
    flow = DC_FLOW.pop(call.from_user.id, None)
    bot.clear_step_handler_by_chat_id(call.message.chat.id)
    if not flow:
        bot.answer_callback_query(call.id, "منقضی شد؛ دوباره از اول شروع کن.", show_alert=True)
        return
    if call.data == "dcf:back":
        call.data = flow["back"]
        bot.process_new_callback_query([call])
        return
    bot.answer_callback_query(call.id)
    flow["cont"](0, None, call.message.message_id)
