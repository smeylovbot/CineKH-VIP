# -*- coding: utf-8 -*-
"""
================================================================
Movie Streaming Website + Telegram Bot + Bakong KHQR Auto Pay
- Admin adds Movie Poster, Video (or URL), and Price via Bot
- Instant Admin Notification & Approval Buttons on KHQR Request
- Health Endpoint (/health) for UptimeRobot Monitoring
- Zero Data Loss via Telegram Private Channel + GitHub Gist Sync
================================================================
"""

import json, logging, time, threading, hashlib, io, os, sys, subprocess, random
import requests as http_req
import telebot
from telebot.types import (
    ReplyKeyboardMarkup,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from flask import Flask, request as flask_request, jsonify, send_from_directory, Response, redirect
from flask_cors import CORS
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# ===============================================================
#  LOGGING & DEPENDENCIES
# ===============================================================
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S"
)
logger = logging.getLogger(__name__)

def _ensure_deps():
    pkgs = {"PIL": "pillow", "qrcode": "qrcode", "flask_cors": "flask-cors"}
    for mod, pkg in pkgs.items():
        try:
            __import__(mod)
        except ImportError:
            subprocess.run(
                [sys.executable, "-m", "pip", "install", pkg, "--break-system-packages", "-q"],
                check=False
            )
_ensure_deps()

# ===============================================================
#  CONFIG (កែប្រែព័ត៌មានខាងក្រោមតាមគណនីរបស់អ្នក)
# ===============================================================
BOT_TOKEN          = "8950984364:AAFg2Ht1kXkt2D1XuhcBLP6O41UQeOF_aNw"
ADMIN_ID           = 8807182741

# 1. បង្កើត Private Channel មួយ រួច Add Bot ជា Admin ហើយយក ID (ឧ. -1001234567890) មកដាក់ទីនេះ
STORAGE_CHANNEL_ID = -1000000000000

# 2. (ជម្រើសការពារបាត់ទិន្នន័យលើ Render) បង្កើត GitHub Personal Access Token (gist scope) & Gist ID
GITHUB_GIST_TOKEN  = ""
GITHUB_GIST_ID     = ""

# Bakong KHQR Config
BAKONG_TOKEN       = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJkYXRhIjp7ImlkIjoiMjI2YTQ5YmJkNWY5NDRhMyJ9LCJpYXQiOjE3OTQxOTIzOTgsImV4cCI6MTgwMTk2ODM5OH0.PggPYpRIIZJA7GzXWWpWnCXcI7VX9-3T3wuy2Pn1e1Y"
BANK_ACCOUNT       = "mon_samnang@bkrt"
MERCHANT_NAME      = "CineKH VIP"
MERCHANT_CITY      = "Phnom Penh"

MIN_DEPOSIT_USD    = 0.50
DEPOSIT_EXPIRE_SEC = 300

# ===============================================================
#  PERSISTENT STORAGE (LOCAL + GITHUB GIST CLOUD BACKUP)
# ===============================================================
DATA_LOCK       = threading.RLock()
WALLETS_FILE    = "aio_wallets.json"
USERS_FILE      = "aio_users.json"
STORE_DEP_FILE  = "aio_store_deposits.json"
MOVIES_FILE     = "aio_movies.json"
PURCHASES_FILE  = "aio_purchases.json"

ALL_FILES = [WALLETS_FILE, USERS_FILE, STORE_DEP_FILE, MOVIES_FILE, PURCHASES_FILE]

def _sync_from_gist():
    if not GITHUB_GIST_TOKEN or not GITHUB_GIST_ID:
        return
    try:
        r = http_req.get(
            f"https://api.github.com/gists/{GITHUB_GIST_ID}",
            headers={"Authorization": f"token {GITHUB_GIST_TOKEN}"},
            timeout=10
        )
        if r.ok:
            files = r.json().get("files", {})
            for fname in ALL_FILES:
                if fname in files and files[fname].get("content"):
                    with open(fname, "w", encoding="utf-8") as f:
                        f.write(files[fname]["content"])
            logger.info("✅ Restored all databases from GitHub Gist Cloud!")
    except Exception as e:
        logger.error(f"Gist restore error: {e}")

def _push_to_gist_async():
    if not GITHUB_GIST_TOKEN or not GITHUB_GIST_ID:
        return
    def _worker():
        with DATA_LOCK:
            payload_files = {}
            for fname in ALL_FILES:
                if os.path.exists(fname):
                    with open(fname, "r", encoding="utf-8") as f:
                        payload_files[fname] = {"content": f.read()}
        try:
            http_req.patch(
                f"https://api.github.com/gists/{GITHUB_GIST_ID}",
                headers={"Authorization": f"token {GITHUB_GIST_TOKEN}"},
                json={"files": payload_files},
                timeout=10
            )
        except Exception as e:
            logger.error(f"Gist backup error: {e}")
    threading.Thread(target=_worker, daemon=True).start()

_sync_from_gist()

def _load(path, default):
    with DATA_LOCK:
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default

def _save(path, data):
    with DATA_LOCK:
        try:
            tmp_path = f"{path}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, path)
            _push_to_gist_async()
        except Exception as e:
            logger.error(f"Save {path}: {e}")

wallets      = _load(WALLETS_FILE, {})
users_db     = _load(USERS_FILE, {})
store_deps   = _load(STORE_DEP_FILE, {})
movies_db    = _load(MOVIES_FILE, {})
purchases_db = _load(PURCHASES_FILE, {})
waiting      = {}

bot = telebot.TeleBot(BOT_TOKEN, parse_mode=None)

def _make_session():
    s = http_req.Session()
    r = Retry(total=2, backoff_factor=1, status_forcelist=[500, 502, 503, 504])
    a = HTTPAdapter(max_retries=r)
    s.mount("http://", a)
    s.mount("https://", a)
    return s

http = _make_session()

def bal(uid):
    with DATA_LOCK:
        return round(float(wallets.get(str(uid), 0.0)), 4)

def add_bal(uid, amt):
    with DATA_LOCK:
        wallets[str(uid)] = round(bal(uid) + float(amt), 4)
        _save(WALLETS_FILE, wallets)

def has_purchased(uid, movie_id):
    with DATA_LOCK:
        m = movies_db.get(movie_id)
        if not m:
            return False
        if float(m.get("price", 0)) <= 0:
            return True
        return movie_id in purchases_db.get(str(uid), [])

# ===============================================================
#  KEYBOARDS
# ===============================================================
def main_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("💳 ដាក់ទឹកប្រាក់", "💰 សមតុល្យរបស់ខ្ញុំ")
    kb.row("🎬 បញ្ជីរឿងទាំងអស់")
    return kb

def admin_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("➕ បន្ថែមរឿងថ្មី", "🎬 គ្រប់គ្រងរឿង")
    kb.row("👥 អ្នកប្រើប្រាស់", "📊 ស្ថិតិ")
    return kb

def cancel_kb():
    kb = ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("✕ Cancel")
    return kb

def deposit_amt_kb():
    amts = [0.5, 1, 2, 5, 10, 20]
    btns, row = [], []
    for a in amts:
        lbl = f"${a:.2f}" if a < 1 else f"${int(a)}"
        row.append(InlineKeyboardButton(lbl, callback_data=f"dep:{a}"))
        if len(row) == 3:
            btns.append(row)
            row = []
    if row:
        btns.append(row)
    btns.append([InlineKeyboardButton("✏️ ផ្ទាល់ខ្លួន", callback_data="dep:custom")])
    return InlineKeyboardMarkup(btns)

def _admin_deposit_kb(dep_id):
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ ដាក់ប្រាក់ឱ្យគេ", callback_data=f"manual_dep:approve:{dep_id}"),
        InlineKeyboardButton("❌ បដិសេធ", callback_data=f"manual_dep:reject:{dep_id}")
    ]])

# ===============================================================
#  BAKONG KHQR LOGIC
# ===============================================================
def _generate_khqr(uid, amount, note=""):
    try:
        from bakong_khqr import KHQR
        k = KHQR(BAKONG_TOKEN)
        qr_str = k.create_qr(
            bank_account  = BANK_ACCOUNT,
            merchant_name = MERCHANT_NAME,
            merchant_city = MERCHANT_CITY,
            amount        = round(float(amount), 2),
            currency      = "USD",
            bill_number   = (str(note) or f"uid{uid}")[:25],
            static        = False,
        )
        return qr_str or ""
    except Exception as e:
        logger.error(f"[_generate_khqr] Error: {e}")
    return ""

def _check_bakong(md5):
    if not md5:
        return False
    try:
        from bakong_khqr import KHQR as _BK
        k = _BK(BAKONG_TOKEN)
        res = k.check_payment(str(md5))
        if res == "PAID":
            return True
        if isinstance(res, dict):
            if str(res.get("responseCode")) == "0" and res.get("data"):
                return True
            if str(res.get("status", "")).upper() == "PAID":
                return True
    except Exception:
        pass

    try:
        r = http.post(
            "https://api-bakong.nbc.gov.kh/v1/check_transaction_by_md5",
            json={"md5": str(md5)},
            headers={
                "Authorization": f"Bearer {BAKONG_TOKEN}",
                "Content-Type": "application/json",
            },
            timeout=10,
        )
        if r.ok:
            data_json = r.json()
            if str(data_json.get("responseCode")) == "0" and data_json.get("data"):
                return True
    except Exception:
        pass
    return False

def _confirm_deposit_if_pending(dep_id, source="Auto"):
    with DATA_LOCK:
        dep = store_deps.get(dep_id)
        if not dep:
            return False, 0.0
        if dep.get("status") == "confirmed":
            return True, bal(dep["uid"])
        if dep.get("status") == "rejected":
            return False, bal(dep["uid"])

        uid_str = str(dep["uid"])
        amount = round(float(dep["amount"]), 2)
        add_bal(uid_str, amount)
        dep["status"] = "confirmed"
        dep["confirmed_via"] = source
        _save(STORE_DEP_FILE, store_deps)
        new_b = bal(uid_str)

    try:
        bot.send_message(
            ADMIN_ID,
            f"✅ <b>បញ្ជាក់ការដាក់ប្រាក់ ({source})!</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🆔 Member ID: <code>{uid_str}</code>\n"
            f"💰 ចំនួន: <b>${amount:.2f}</b>\n"
            f"💳 សមតុល្យថ្មី: <b>${new_b:.2f}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass
    return True, new_b

def _watch_deposit(uid, uid_str, dep_id, amount, sent_msg_id=None):
    deadline = time.time() + DEPOSIT_EXPIRE_SEC
    while time.time() < deadline:
        with DATA_LOCK:
            dep = store_deps.get(dep_id)
            if not dep or dep.get("status") != "pending":
                return
            md5 = dep.get("md5", "")

        if md5 and _check_bakong(md5):
            ok, new_b = _confirm_deposit_if_pending(dep_id, source="Bakong Auto")
            if ok and uid is not None:
                try:
                    bot.send_message(
                        uid,
                        f"✅ <b>ដាក់ទឹកប្រាក់ជោគជ័យ!</b>\n💰 ចំនួន: <b>${amount:.2f}</b>\n💳 សមតុល្យ: <b>${new_b:.2f}</b>",
                        parse_mode="HTML",
                        reply_markup=main_kb()
                    )
                except Exception:
                    pass
            return
        time.sleep(3)

    with DATA_LOCK:
        dep = store_deps.get(dep_id)
        if dep and dep.get("status") == "pending":
            dep["status"] = "expired"
            _save(STORE_DEP_FILE, store_deps)

def _send_deposit_qr(uid, amount):
    uid_str = str(uid)
    qr_str = _generate_khqr(uid, amount, f"uid{uid}_{int(time.time())}")
    if not qr_str:
        bot.send_message(uid, "⚠️ មានបញ្ហា Generate QR!", parse_mode="HTML", reply_markup=main_kb())
        return

    try:
        from bakong_khqr import KHQR as _BK
        md5_hash = _BK(BAKONG_TOKEN).generate_md5(qr_str)
    except Exception:
        md5_hash = hashlib.md5(qr_str.encode()).hexdigest()

    dep_id = f"dep_{uid}_{int(time.time())}"
    with DATA_LOCK:
        store_deps[dep_id] = {
            "uid": uid_str,
            "amount": amount,
            "status": "pending",
            "md5": md5_hash,
            "qr_str": qr_str,
        }
        _save(STORE_DEP_FILE, store_deps)

    cap = (
        f"💳 <b>ដាក់ទឹកប្រាក់ (Auto Check Bakong)</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🆔 Member ID សម្រាប់ចូល Website: <code>{uid_str}</code>\n"
        f"💰 ចំនួន: <b>${amount:.2f}</b>\n"
        f"⏱ សុពលភាព: <b>05:00 នាទី</b>"
    )

    try:
        bot.send_message(
            ADMIN_ID,
            f"📥 <b>សំណើដាក់ប្រាក់ថ្មី (Bot)</b>\n━━━━━━━━━━━━━━━━━━\n🆔 User: <code>{uid_str}</code>\n💰 ចំនួន: <b>${amount:.2f}</b>",
            parse_mode="HTML",
            reply_markup=_admin_deposit_kb(dep_id)
        )
    except Exception:
        pass

    try:
        import qrcode as _qrc
        qr = _qrc.QRCode(box_size=6, border=2)
        qr.add_data(qr_str)
        qr.make(fit=True)
        img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        img_buf = io.BytesIO()
        img.save(img_buf, format="PNG")
        img_buf.seek(0)
        sent_msg = bot.send_photo(uid, img_buf, caption=cap, parse_mode="HTML")
        sent_msg_id = sent_msg.message_id
    except Exception:
        sent_msg = bot.send_message(uid, f"{cap}\n\n<code>{qr_str}</code>", parse_mode="HTML")
        sent_msg_id = sent_msg.message_id

    threading.Thread(
        target=_watch_deposit,
        args=(uid, uid_str, dep_id, amount, sent_msg_id),
        daemon=True
    ).start()

# ===============================================================
#  BOT HANDLERS (ADMIN ADD MOVIES & USER MENU)
# ===============================================================
def _track_user(message):
    with DATA_LOCK:
        uid_str = str(message.chat.id)
        u = message.from_user
        users_db[uid_str] = {
            "name": u.first_name or "",
            "username": u.username or "",
            "last": int(time.time()),
        }
        _save(USERS_FILE, users_db)
        wallets.setdefault(uid_str, 0.0)

@bot.message_handler(commands=["start"])
def cmd_start(message):
    uid = message.chat.id
    waiting.pop(uid, None)
    _track_user(message)
    if uid == ADMIN_ID:
        bot.send_message(
            uid,
            f"🎬 <b>Admin Panel - គ្រប់គ្រង Website មើលរឿង</b>\n━━━━━━━━━━━━━━━━━━\nចុច <b>➕ បន្ថែមរឿងថ្មី</b> ដើម្បីបង្ហោះរឿងចូល Website។",
            parse_mode="HTML",
            reply_markup=admin_kb()
        )
        return
    b = bal(uid)
    bot.send_message(
        uid,
        f"🎬 <b>សូមស្វាគមន៍មកកាន់ CineKH VIP!</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🆔 លេខកូដគណនី (Member ID): <code>{uid}</code>\n"
        f"💳 សមតុល្យរបស់អ្នក: <b>${b:.2f}</b>\n\n"
        f"👉 ប្រើលេខកូដ <code>{uid}</code> ដើម្បី Login និងមើលរឿងនៅលើ Website!",
        parse_mode="HTML",
        reply_markup=main_kb()
    )

@bot.callback_query_handler(func=lambda c: c.data.startswith("dep:"))
def cb_dep(call):
    uid = call.message.chat.id
    val = call.data[4:]
    bot.answer_callback_query(call.id)
    if val == "custom":
        waiting[uid] = "dep_custom"
        bot.send_message(uid, "✏️ <b>ផ្ញើចំនួន $ ដែលចង់ដាក់ (ចាប់ពី 0.50$):</b>", parse_mode="HTML", reply_markup=cancel_kb())
        return
    waiting.pop(uid, None)
    _send_deposit_qr(uid, float(val))

@bot.callback_query_handler(func=lambda c: c.data.startswith("manual_dep:"))
def cb_manual_dep(call):
    uid = call.message.chat.id
    if uid != ADMIN_ID:
        return
    _, action, dep_id = call.data.split(":", 2)
    with DATA_LOCK:
        dep = store_deps.get(dep_id)
        if not dep:
            bot.answer_callback_query(call.id, "❌ រកមិនឃើញ!", show_alert=True)
            return
        target_uid = str(dep["uid"])
        amount = round(float(dep["amount"]), 2)

    if action == "approve":
        _, new_b = _confirm_deposit_if_pending(dep_id, source="Admin Manual")
        bot.answer_callback_query(call.id, "✅ បានបញ្ជាក់រួចរាល់!")
        bot.edit_message_text(
            f"✅ <b>បានដាក់ប្រាក់ឱ្យគេរួចរាល់!</b>\n━━━━━━━━━━━━━━━━━━\n🆔 Member: <code>{target_uid}</code>\n💰 ចំនួន: <b>${amount:.2f}</b>\n💳 សមតុល្យថ្មី: <b>${new_b:.2f}</b>",
            uid, call.message.message_id, parse_mode="HTML"
        )
        if target_uid.isdigit():
            try:
                bot.send_message(
                    int(target_uid),
                    f"✅ <b>ដាក់ទឹកប្រាក់បានជោគជ័យ +${amount:.2f}!</b>\n💳 សមតុល្យ: <b>${new_b:.2f}</b>",
                    parse_mode="HTML"
                )
            except Exception:
                pass
    elif action == "reject":
        with DATA_LOCK:
            dep["status"] = "rejected"
            _save(STORE_DEP_FILE, store_deps)
        bot.answer_callback_query(call.id, "❌ បានបដិសេធ!")
        bot.edit_message_text(
            f"❌ <b>បានបដិសេធសំណើដាក់ប្រាក់!</b>\n━━━━━━━━━━━━━━━━━━\n🆔 Member: <code>{target_uid}</code>\n💰 ចំនួន: <b>${amount:.2f}</b>",
            uid, call.message.message_id, parse_mode="HTML"
        )

@bot.callback_query_handler(func=lambda c: c.data.startswith("del_movie:"))
def cb_del_movie(call):
    if call.message.chat.id != ADMIN_ID:
        return
    mid = call.data.split(":", 1)[1]
    with DATA_LOCK:
        if mid in movies_db:
            title = movies_db[mid].get("title", "")
            del movies_db[mid]
            _save(MOVIES_FILE, movies_db)
            bot.answer_callback_query(call.id, f"🗑 បានលុបរឿង {title}!")
            bot.edit_message_text(f"🗑 បានលុបរឿង <b>{title}</b> ចេញពី Website រួចរាល់!", ADMIN_ID, call.message.message_id, parse_mode="HTML")
        else:
            bot.answer_callback_query(call.id, "❌ រកមិនឃើញរឿងនេះទេ!")

@bot.message_handler(content_types=["photo", "video", "document"])
def handle_admin_media(message):
    uid = message.chat.id
    if uid != ADMIN_ID:
        return
    state = waiting.get(uid)
    if not isinstance(state, dict):
        return

    if state.get("step") == "movie_poster":
        if message.content_type != "photo":
            bot.send_message(uid, "❌ សូមផ្ញើជា <b>រូបភាព (Photo)</b> សម្រាប់ដាក់មុខរឿង!", parse_mode="HTML")
            return
        file_id = message.photo[-1].file_id
        if STORAGE_CHANNEL_ID != -1000000000000:
            try:
                fwd = bot.send_photo(STORAGE_CHANNEL_ID, file_id, caption=f"🖼 Poster: {state.get('title')}")
                file_id = fwd.photo[-1].file_id
            except Exception as e:
                logger.warning(f"Storage channel photo warn: {e}")

        state["poster_file_id"] = file_id
        state["step"] = "movie_video"
        bot.send_message(
            uid,
            "✅ <b>ទទួលបានរូបភាពមុខរឿងហើយ!</b>\n\n"
            "🎥 ឥឡូវសូមផ្ញើ <b>វីដេអូរឿង (Video File)</b> ឬផ្ញើជា <b>Link វីដេអូ (URL)</b>៖",
            parse_mode="HTML",
            reply_markup=cancel_kb()
        )
        return

    if state.get("step") == "movie_video":
        video_file_id = ""
        if message.content_type == "video":
            video_file_id = message.video.file_id
        elif message.content_type == "document" and (message.document.mime_type or "").startswith("video"):
            video_file_id = message.document.file_id
        else:
            bot.send_message(uid, "❌ សូមផ្ញើជា <b>វីដេអូ (Video)</b> ឬ <b>Link URL</b>!", parse_mode="HTML")
            return

        if STORAGE_CHANNEL_ID != -1000000000000:
            try:
                fwd = bot.send_video(STORAGE_CHANNEL_ID, video_file_id, caption=f"🎬 Movie: {state.get('title')}")
                video_file_id = fwd.video.file_id if fwd.video else fwd.document.file_id
            except Exception as e:
                logger.warning(f"Storage channel video warn: {e}")

        state["video_file_id"] = video_file_id
        state["video_url"] = ""
        state["step"] = "movie_price"
        bot.send_message(
            uid,
            "✅ <b>ទទួលបានវីដេអូរឿងហើយ!</b>\n\n"
            "💲 សូមបញ្ចូល <b>តម្លៃរឿង ($)</b> (ឧទាហរណ៍៖ <code>0.50</code> ឬ <code>1.00</code> ឬ <code>0</code> បើឱ្យមើលហ្វ្រី)៖",
            parse_mode="HTML",
            reply_markup=cancel_kb()
        )
        return

@bot.message_handler(func=lambda m: True)
def handle_text(message):
    uid  = message.chat.id
    text = message.text.strip() if message.text else ""
    step = waiting.get(uid)

    _track_user(message)

    if text in ("✕ Cancel", "❌ Cancel", "❌ បោះបង់"):
        waiting.pop(uid, None)
        bot.send_message(uid, "🏠 ត្រឡប់ទៅ Menu ដើម", reply_markup=admin_kb() if uid == ADMIN_ID else main_kb())
        return

    if uid == ADMIN_ID:
        if text == "➕ បន្ថែមរឿងថ្មី":
            waiting[uid] = {"step": "movie_title"}
            bot.send_message(uid, "🎬 <b>បន្ថែមរឿងថ្មីចូល Website</b>\n━━━━━━━━━━━━━━━━━━\nសូមវាយបញ្ចូល <b>ចំណងជើងរឿង</b>៖", parse_mode="HTML", reply_markup=cancel_kb())
            return

        if isinstance(step, dict):
            s = step.get("step")
            if s == "movie_title":
                step["title"] = text
                step["step"] = "movie_desc"
                bot.send_message(uid, "📝 សូមវាយបញ្ចូល <b>ការពិពណ៌នាសង្ខេបអំពីរឿង</b> (ឬវាយ <code>-</code> ដើម្បីរំលង)៖", parse_mode="HTML", reply_markup=cancel_kb())
                return

            if s == "movie_desc":
                step["desc"] = "" if text == "-" else text
                step["step"] = "movie_poster"
                bot.send_message(uid, "🖼 សូមផ្ញើ <b>រូបភាពមុខរឿង (Poster Photo)</b>៖", parse_mode="HTML", reply_markup=cancel_kb())
                return

            if s == "movie_video":
                if text.startswith("http://") or text.startswith("https://"):
                    step["video_file_id"] = ""
                    step["video_url"] = text
                    step["step"] = "movie_price"
                    bot.send_message(uid, "💲 សូមបញ្ចូល <b>តម្លៃរឿង ($)</b> (ឧទាហរណ៍៖ <code>0.50</code> ឬ <code>1.50</code>)៖", parse_mode="HTML", reply_markup=cancel_kb())
                else:
                    bot.send_message(uid, "❌ សូមផ្ញើជា <b>File វីដេអូ</b> ឬ <b>Link https://...</b>!", parse_mode="HTML")
                return

            if s == "movie_price":
                try:
                    price = round(float(text.replace("$", "")), 2)
                    if price < 0:
                        raise ValueError
                except Exception:
                    bot.send_message(uid, "❌ តម្លៃមិនត្រឹមត្រូវ! សូមបញ្ចូលជាលេខ (ឧ. <code>0.50</code>)៖", parse_mode="HTML")
                    return

                movie_id = f"mov_{int(time.time())}_{random.randint(100,999)}"
                with DATA_LOCK:
                    movies_db[movie_id] = {
                        "id": movie_id,
                        "title": step["title"],
                        "desc": step.get("desc", ""),
                        "price": price,
                        "poster_file_id": step.get("poster_file_id", ""),
                        "video_file_id": step.get("video_file_id", ""),
                        "video_url": step.get("video_url", ""),
                        "created_at": time.strftime("%Y-%m-%d %H:%M:%S")
                    }
                    _save(MOVIES_FILE, movies_db)

                waiting.pop(uid, None)
                bot.send_message(
                    uid,
                    f"🎉 <b>បានបង្ហោះរឿងចូល Website ជោគជ័យ!</b>\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"🎬 រឿង: <b>{step['title']}</b>\n"
                    f"💲 តម្លៃ: <b>${price:.2f}</b>\n"
                    f"🛡 ស្ថានភាព: <b>រក្សាទុកអចិន្ត្រៃយ៍ (មិនបាត់បង់)</b>",
                    parse_mode="HTML",
                    reply_markup=admin_kb()
                )
                return

        if text == "🎬 គ្រប់គ្រងរឿង":
            with DATA_LOCK:
                if not movies_db:
                    bot.send_message(uid, "📭 មិនទាន់មានរឿងនៅលើ Website ទេ។", reply_markup=admin_kb())
                    return
                for m_id, m in list(movies_db.items()):
                    kb = InlineKeyboardMarkup([[InlineKeyboardButton("🗑 លុបរឿងនេះ", callback_data=f"del_movie:{m_id}")]])
                    bot.send_message(
                        uid,
                        f"🎬 <b>{m['title']}</b>\n💲 តម្លៃ: <b>${float(m['price']):.2f}</b>\n🆔 ID: <code>{m_id}</code>",
                        parse_mode="HTML",
                        reply_markup=kb
                    )
            return

        if text == "👥 អ្នកប្រើប្រាស់":
            with DATA_LOCK:
                lines = ["<b>👥 បញ្ជីសមាជិក</b>\n━━━━━━━━━━━━━━━━━━"]
                for m_id, m_bal in list(wallets.items())[:30]:
                    lines.append(f"🆔 <code>{m_id}</code> · 💰 <b>${float(m_bal):.2f}</b>")
            bot.send_message(uid, "\n".join(lines)[:4000], parse_mode="HTML", reply_markup=admin_kb())
            return

        if text == "📊 ស្ថិតិ":
            with DATA_LOCK:
                total_deps = sum(float(d.get("amount", 0)) for d in store_deps.values() if d.get("status") == "confirmed")
                total_sales = sum(len(v) for v in purchases_db.values())
            bot.send_message(
                uid,
                f"📊 <b>ស្ថិតិប្រព័ន្ធ</b>\n━━━━━━━━━━━━━━━━━━\n"
                f"🎬 ចំនួនរឿងសរុប: <b>{len(movies_db)}</b>\n"
                f"👥 សមាជិកសរុប: <b>{len(wallets)}</b>\n"
                f"🎟 ចំនួនការទិញរឿង: <b>{total_sales}</b>\n"
                f"💰 ប្រាក់ដាក់សរុប: <b>${total_deps:.2f}</b>",
                parse_mode="HTML",
                reply_markup=admin_kb()
            )
            return

    if step == "dep_custom":
        try:
            amount = float(text.replace("$", ""))
            if amount < MIN_DEPOSIT_USD:
                raise ValueError
            waiting.pop(uid, None)
            _send_deposit_qr(uid, amount)
        except Exception:
            bot.send_message(uid, f"❌ សូមបញ្ចូលចាប់ពី ${MIN_DEPOSIT_USD:.2f} ឡើងទៅ!", parse_mode="HTML", reply_markup=cancel_kb())
        return

    if text == "💳 ដាក់ទឹកប្រាក់":
        bot.send_message(uid, "💳 <b>ជ្រើសរើសចំនួនទឹកប្រាក់ដែលចង់ដាក់៖</b>", parse_mode="HTML", reply_markup=deposit_amt_kb())
        return

    if text == "💰 សមតុល្យរបស់ខ្ញុំ":
        bot.send_message(
            uid,
            f"🆔 Member ID: <code>{uid}</code>\n💳 សមតុល្យបច្ចុប្បន្ន: <b>${bal(uid):.2f}</b>",
            parse_mode="HTML",
            reply_markup=main_kb()
        )
        return

    if text == "🎬 បញ្ជីរឿងទាំងអស់":
        with DATA_LOCK:
            if not movies_db:
                bot.send_message(uid, "📭 មិនទាន់មានរឿងថ្មីទេ!", reply_markup=main_kb())
                return
            lines = ["🎬 <b>បញ្ជីរឿងក្នុង Website</b>\n━━━━━━━━━━━━━━━━━━"]
            for m in movies_db.values():
                lines.append(f"• <b>{m['title']}</b> — 💲 <b>${float(m['price']):.2f}</b>")
            lines.append(f"\n👉 ចូលមើលនៅលើ Website ដោយប្រើ ID: <code>{uid}</code>")
        bot.send_message(uid, "\n".join(lines)[:4000], parse_mode="HTML", reply_markup=main_kb())
        return

# ===============================================================
#  FLASK WEB API + TELEGRAM MEDIA STREAMING PROXY
# ===============================================================
flask_app = Flask(__name__)
CORS(flask_app)

@flask_app.route("/")
def serve_index():
    return send_from_directory(".", "index.html")

@flask_app.route("/health")
def health():
    return jsonify({"status": "running", "bot": "CineKH-VIP"}), 200

@flask_app.route("/media/poster/<movie_id>")
def serve_poster(movie_id):
    with DATA_LOCK:
        m = movies_db.get(movie_id)
    if not m or not m.get("poster_file_id"):
        return "Not Found", 404
    try:
        file_info = bot.get_file(m["poster_file_id"])
        tg_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_info.file_path}"
        r = http.get(tg_url, stream=True, timeout=15)
        return Response(r.content, content_type=r.headers.get("Content-Type", "image/jpeg"))
    except Exception as e:
        return str(e), 500

@flask_app.route("/media/video/<movie_id>")
def serve_video(movie_id):
    uid = str(flask_request.args.get("uid", "")).strip()
    if not uid or not has_purchased(uid, movie_id):
        return jsonify({"ok": False, "error": "សូមដាក់លុយ និងទិញរឿងនេះជាមុនសិន!"}), 403

    with DATA_LOCK:
        m = movies_db.get(movie_id)
    if not m:
        return "Movie not found", 404

    if m.get("video_url"):
        return redirect(m["video_url"])

    if m.get("video_file_id"):
        try:
            file_info = bot.get_file(m["video_file_id"])
            tg_url = f"https://api.telegram.org/file/bot{BOT_TOKEN}/{file_info.file_path}"
            req_headers = {}
            if "Range" in flask_request.headers:
                req_headers["Range"] = flask_request.headers["Range"]
            r = http.get(tg_url, headers=req_headers, stream=True, timeout=30)
            resp_headers = {
                "Content-Type": r.headers.get("Content-Type", "video/mp4"),
                "Accept-Ranges": "bytes",
            }
            if "Content-Range" in r.headers:
                resp_headers["Content-Range"] = r.headers["Content-Range"]
            if "Content-Length" in r.headers:
                resp_headers["Content-Length"] = r.headers["Content-Length"]
            return Response(r.iter_content(chunk_size=1024 * 256), status=r.status_code, headers=resp_headers)
        except Exception as e:
            return f"Video stream error: {e}", 500

    return "No video source", 404

@flask_app.route("/api/movies", methods=["GET"])
def api_get_movies():
    uid = str(flask_request.args.get("uid", "")).strip()
    with DATA_LOCK:
        if uid:
            wallets.setdefault(uid, 0.0)
            _save(WALLETS_FILE, wallets)
        user_bal = bal(uid) if uid else 0.0
        result = []
        for m_id, m in reversed(list(movies_db.items())):
            unlocked = has_purchased(uid, m_id) if uid else (float(m.get("price", 0)) <= 0)
            result.append({
                "id": m_id,
                "title": m.get("title", ""),
                "desc": m.get("desc", ""),
                "price": float(m.get("price", 0)),
                "poster_url": f"/media/poster/{m_id}",
                "unlocked": unlocked,
                "created_at": m.get("created_at", "")
            })
    return jsonify({"ok": True, "uid": uid, "balance": user_bal, "movies": result})

@flask_app.route("/api/buy_movie", methods=["POST"])
def api_buy_movie():
    data = flask_request.get_json(silent=True) or {}
    uid = str(data.get("uid", "")).strip()
    movie_id = str(data.get("movie_id", "")).strip()

    if not uid or not movie_id:
        return jsonify({"ok": False, "error": "សូមបញ្ចូល Member ID ជាមុនសិន!"}), 400

    with DATA_LOCK:
        m = movies_db.get(movie_id)
        if not m:
            return jsonify({"ok": False, "error": "រកមិនឃើញរឿងនេះទេ!"}), 404

        if has_purchased(uid, movie_id):
            return jsonify({"ok": True, "already_owned": True, "balance": bal(uid)})

        price = round(float(m.get("price", 0)), 2)
        current_bal = bal(uid)
        if current_bal < price:
            return jsonify({
                "ok": False,
                "need_deposit": True,
                "error": f"សមតុល្យរបស់អ្នក (${current_bal:.2f}) មិនគ្រប់សម្រាប់ទិញរឿងនេះ (${price:.2f}) ទេ! សូមដាក់លុយចូលសិន។"
            }), 402

        wallets[uid] = round(current_bal - price, 4)
        _save(WALLETS_FILE, wallets)

        purchases_db.setdefault(uid, [])
        purchases_db[uid].append(movie_id)
        _save(PURCHASES_FILE, purchases_db)
        new_b = bal(uid)

    try:
        bot.send_message(
            ADMIN_ID,
            f"🎟 <b>មានអ្នកទិញរឿងថ្មី!</b>\n━━━━━━━━━━━━━━━━━━\n🆔 Member: <code>{uid}</code>\n🎬 រឿង: <b>{m['title']}</b>\n💰 តម្លៃ: <b>${price:.2f}</b>",
            parse_mode="HTML"
        )
    except Exception:
        pass

    return jsonify({"ok": True, "balance": new_b})

@flask_app.route("/api/create_khqr", methods=["POST"])
def api_create_khqr():
    data = flask_request.get_json(silent=True) or {}
    mid = str(data.get("uid", "")).strip()
    if not mid:
        return jsonify({"ok": False, "error": "សូមបញ្ចូល Member ID ជាមុនសិន!"}), 400
    try:
        amount = round(float(data.get("amount", 0)), 2)
    except Exception:
        return jsonify({"ok": False, "error": "ចំនួនទឹកប្រាក់មិនត្រឹមត្រូវ!"}), 400

    if amount < MIN_DEPOSIT_USD:
        return jsonify({"ok": False, "error": f"ចំនួនទឹកប្រាក់ត្រូវចាប់ពី ${MIN_DEPOSIT_USD:.2f} ឡើងទៅ!"}), 400

    qr_str = _generate_khqr(mid, amount, f"cine_{int(time.time())}")
    if not qr_str:
        return jsonify({"ok": False, "error": "មិនអាចបង្កើត Bakong KHQR បានទេ!"}), 500

    try:
        from bakong_khqr import KHQR as _BK
        md5_hash = _BK(BAKONG_TOKEN).generate_md5(qr_str)
    except Exception:
        md5_hash = hashlib.md5(qr_str.encode()).hexdigest()

    dep_id = f"web_{mid}_{int(time.time())}"
    with DATA_LOCK:
        store_deps[dep_id] = {
            "uid": mid,
            "amount": amount,
            "status": "pending",
            "md5": md5_hash,
            "qr_str": qr_str,
        }
        _save(STORE_DEP_FILE, store_deps)

    try:
        admin_txt = (
            f"🌐 <b>សំណើដាក់ប្រាក់ពី Website (KHQR)!</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"🆔 Member ID: <code>{mid}</code>\n"
            f"💰 ចំនួន: <b>${amount:.2f}</b>"
        )
        bot.send_message(ADMIN_ID, admin_txt, parse_mode="HTML", reply_markup=_admin_deposit_kb(dep_id))
    except Exception as e:
        logger.error(f"[api_create_khqr] Admin notification error: {e}")

    threading.Thread(
        target=_watch_deposit,
        args=(None, mid, dep_id, amount, None),
        daemon=True
    ).start()

    return jsonify({"ok": True, "dep_id": dep_id, "qr_str": qr_str, "amount": amount})

@flask_app.route("/api/check_khqr/<dep_id>", methods=["GET"])
def api_check_khqr(dep_id):
    with DATA_LOCK:
        dep = store_deps.get(dep_id)
        if not dep:
            return jsonify({"ok": False, "error": "រកមិនឃើញវិក្កយបត្រ!"}), 404
        if dep.get("status") == "confirmed":
            return jsonify({"ok": True, "status": "PAID", "balance": bal(dep["uid"])})
        md5 = dep.get("md5", "")

    if md5 and _check_bakong(md5):
        ok, new_b = _confirm_deposit_if_pending(dep_id, source="Bakong Web Auto")
        if ok:
            return jsonify({"ok": True, "status": "PAID", "balance": new_b})
    return jsonify({"ok": True, "status": "PENDING"})

def run_flask():
    port = int(os.environ.get("PORT", 5055))
    logger.info(f"Movie Website Server running on port {port}")
    flask_app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)

if __name__ == "__main__":
    threading.Thread(target=run_flask, daemon=True).start()
    time.sleep(1)
    bot.infinity_polling(timeout=20, long_polling_timeout=15)
