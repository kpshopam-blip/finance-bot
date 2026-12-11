import os
import json
import datetime
import threading
import urllib.request
from flask import Flask, request, abort
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError, LineBotApiError
from linebot.models import MessageEvent, TextMessage, TextSendMessage, JoinEvent, FileMessage, MemberJoinedEvent, MemberLeftEvent
import gspread
from oauth2client.service_account import ServiceAccountCredentials

# --- ส่วนตั้งค่า (แก้ไขตรงนี้) ---
LINE_CHANNEL_ACCESS_TOKEN = 'lVhohtPhKOMihlJw2qAqDhV7J+lNdDoeGbR9mpW0+lwx2cYnmV+qsKlnlOVXDa+Qo8JeSN8BuCBwg26S2n8VsC0lGd+1sWfO0yh8gkG2IIQGu8uSwDykY7FhYPTP6xcP/q7vcB8iEVdhuKN+UATwoAdB04t89/1O/w1cDnyilFU='
LINE_CHANNEL_SECRET = '1e233aeba9151417a68ce59b5e0423e4'
GOOGLE_SHEET_NAME = 'ระบบนับจำนวนเคส'
MEMBER_LOG_SHEET_NAME = 'MemberLog'
USER_CACHE_SHEET_NAME = 'UserCache'
BOT_LABEL = 'DL+'
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '9285650562:AAF9-SbljZscKOMfM3BE3WE1TtqjsKTOUZg').strip()
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID', '-5022753334').strip()
TELEGRAM_NOTIFY_ON_LEAVE = True
CREDENTIALS_FILE = 'credentials.json'
ADMIN_SYNC_TOKEN = os.environ.get('ADMIN_SYNC_TOKEN', '').strip()

app = Flask(__name__)

line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)

# --- ฟังก์ชันเชื่อมต่อ Google Sheets ---
def get_worksheet(sheet_name):
    scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME)
    return sheet.worksheet(sheet_name)

def get_or_create_worksheet(sheet_name, headers=None):
    scope = ['https://spreadsheets.google.com/feeds', 'https://www.googleapis.com/auth/drive']
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME)
    try:
        ws = sheet.worksheet(sheet_name)
    except gspread.exceptions.WorksheetNotFound:
        ws = sheet.add_worksheet(title=sheet_name, rows=1000, cols=10)
        if headers:
            ws.append_row(headers)
    return ws

# ==========================================
# 🔧 ฟังก์ชันใหม่: ดึงชื่อกลุ่มจาก LINE และอัปเดตลง Sheet อัตโนมัติ
# ==========================================
def sync_group_name(group_id):
    try:
        summary = line_bot_api.get_group_summary(group_id)
        current_line_name = summary.group_name
    except:
        current_line_name = f"Group_{group_id[-4:]}"

    try:
        sh = get_worksheet('Shops')
        try:
            cell = sh.find(group_id)
            stored_name = sh.cell(cell.row, 2).value
            
            if stored_name != current_line_name:
                sh.update_cell(cell.row, 2, current_line_name)
            
            return current_line_name

        except:
            sh.append_row([group_id, current_line_name])
            return current_line_name

    except Exception as e:
        print(f"Error syncing group name: {e}")
        return current_line_name

def sync_all_group_names_silent(start_row=1, limit=10):
    sh = get_worksheet('Shops')
    rows = sh.get_all_values()

    checked_count = 0
    updated_count = 0
    skipped_count = 0
    error_count = 0
    changes = []
    errors = []
    processed_count = 0
    next_start_row = None

    for row_number, row in enumerate(rows, start=1):
        if row_number < start_row:
            continue

        if processed_count >= limit:
            next_start_row = row_number
            break

        group_id = row[0].strip() if len(row) > 0 and row[0] else ""
        stored_name = row[1].strip() if len(row) > 1 and row[1] else ""

        if not group_id or group_id.lower() == "group_id":
            skipped_count += 1
            processed_count += 1
            continue

        try:
            summary = line_bot_api.get_group_summary(group_id)
            current_line_name = summary.group_name
            checked_count += 1
            processed_count += 1

            if stored_name != current_line_name:
                sh.update_cell(row_number, 2, current_line_name)
                updated_count += 1
                changes.append({
                    "group_id": group_id,
                    "old_name": stored_name,
                    "new_name": current_line_name
                })

        except Exception as e:
            error_count += 1
            processed_count += 1
            errors.append({
                "group_id": group_id,
                "error": str(e)
            })

    return {
        "checked": checked_count,
        "updated": updated_count,
        "skipped": skipped_count,
        "processed": processed_count,
        "total_rows": len(rows),
        "start_row": start_row,
        "limit": limit,
        "next_start_row": next_start_row,
        "errors": error_count,
        "changes": changes,
        "error_details": errors
    }

# ==========================================
# ฟังก์ชันแยกประเภทข้อความ (เหมือนเดิม)
# ==========================================
def classify_message(text):
    text = text.lower().strip()

    # 1. เช็คคำถาม (ไม่นับ)
    question_words = [
        "ไหม", "มั้ย", "มั๊ย", "ยัง", "หรอ", "รึเปล่า", "หรือเปล่า",
        "ได้ปะ", "ได้ป่ะ", "รึยัง", "หรือยัง", "?", "สอบถาม","ขอ",
        "ด้วย","หน่อย","ป่ะ","ปะ","หรือไม่","ใช่ไหม","แจ้ง","ขอบคุณ",
        "รอผล","รอ","การ","ไม่","ก่อน","เช็ค","จาก","หลัง","ไม่อนุมัติ"
        ,"นะคะ","นะค่ะ","แล้ว"
    ]
    for word in question_words:
        if word in text:
            return None 

    # 2. เช็คคำอนุมัติ -> คอลัมน์ D
    approve_keywords = [
        "อนุมัติ", "อนุมัติครับ", "อนุมัติค่ะ","อนุมัต","อนมัติ"
    ]
    for word in approve_keywords:
        if word in text:
            return 'approve' 

    # 3. เช็คคำปล่อยเครื่อง -> คอลัมน์ E
    release_keywords = [
        "ปล่อยเครื่อง", "ปล่อยได้", "ปล่อยเลย", "ปล่อยเคส", "ปล่อย", "ปล่่อย","ปลอย"
    ]
    for word in release_keywords:
        if word in text:
            return 'release' 

    return None

# ==========================================
# Route
# ==========================================
@app.route("/")
def home():
    return "Hello, Boss! I am awake and working."

@app.route("/admin/sync-groups", methods=['GET'])
def admin_sync_groups():
    if not ADMIN_SYNC_TOKEN:
        return "ADMIN_SYNC_TOKEN is not set.", 500

    if request.args.get('token') != ADMIN_SYNC_TOKEN:
        abort(403)

    try:
        start_row = int(request.args.get('start', 1))
        limit = int(request.args.get('limit', 10))
        start_row = max(start_row, 1)
        limit = min(max(limit, 1), 50)

        result = sync_all_group_names_silent(start_row=start_row, limit=limit)
        lines = [
            "Group name sync completed.",
            f"Start row: {result['start_row']}",
            f"Limit: {result['limit']}",
            f"Processed: {result['processed']} / {result['total_rows']}",
            f"Checked: {result['checked']}",
            f"Updated: {result['updated']}",
            f"Skipped: {result['skipped']}",
            f"Errors: {result['errors']}"
        ]

        if result['next_start_row']:
            lines.append("")
            lines.append(
                "Next URL: "
                f"/admin/sync-groups?token={request.args.get('token')}"
                f"&start={result['next_start_row']}&limit={result['limit']}"
            )

        if result['changes']:
            lines.append("")
            lines.append("Updated groups:")
            for change in result['changes']:
                lines.append(f"- {change['old_name']} -> {change['new_name']}")

        if result['error_details']:
            lines.append("")
            lines.append("Errors:")
            for error in result['error_details']:
                lines.append(f"- {error['group_id']}: {error['error']}")

        return "\n".join(lines), 200, {'Content-Type': 'text/plain; charset=utf-8'}

    except Exception as e:
        return f"Group name sync failed: {e}", 500

@app.route("/callback", methods=['POST'])
def callback():
    signature = request.headers['X-Line-Signature']
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return 'OK'

@handler.add(JoinEvent)
def handle_join(event):
    group_id = event.source.group_id
    group_name = sync_group_name(group_id)
    reply_msg = f"✅ บันทึกชื่อร้านเรียบร้อย:\n{group_name}\n\nเริ่มงานได้เลยครับ!"
    line_bot_api.reply_message(event.reply_token, TextSendMessage(text=reply_msg))

# ==========================================
# บันทึกรายชื่อสมาชิกใหม่ที่เข้ากลุ่ม / ออกจากกลุ่ม แบบเงียบๆ (ถูกกฎ LINE Messaging API)
# ==========================================
MEMBER_LOG_HEADERS = [
    "วัน-เวลาที่เข้า (เวลาไทย)",
    "ชื่อกลุ่ม",
    "Group ID",
    "ชื่อ LINE",
    "User ID",
    "รูปโปรไฟล์",
    "สถานะ",
    "วัน-เวลาที่ออก/โดนลบ (เวลาไทย)"
]

USER_CACHE_HEADERS = [
    "User ID",
    "ชื่อ LINE",
    "รูปโปรไฟล์",
    "อัปเดตล่าสุด (เวลาไทย)"
]

_user_cache = {}
_user_cache_loaded = False
_user_cache_pending = set()
_user_cache_lock = threading.Lock()


def get_user_cache_sheet():
    sh = get_or_create_worksheet(USER_CACHE_SHEET_NAME, headers=USER_CACHE_HEADERS)
    first_row = sh.row_values(1)
    if not first_row:
        sh.append_row(USER_CACHE_HEADERS)
    return sh


def _ensure_user_cache_loaded():
    global _user_cache_loaded
    if _user_cache_loaded:
        return
    with _user_cache_lock:
        if _user_cache_loaded:
            return
        try:
            sh = get_user_cache_sheet()
            rows = sh.get_all_values()
            for row in rows[1:]:
                uid = row[0].strip() if len(row) > 0 and row[0] else ""
                name = row[1].strip() if len(row) > 1 and row[1] else ""
                pic = row[2].strip() if len(row) > 2 and row[2] else ""
                if uid and name:
                    _user_cache[uid] = {"name": name, "picture_url": pic}
            _user_cache_loaded = True
            print(f"Loaded {len(_user_cache)} users into UserCache")
        except Exception as e:
            print(f"Error loading UserCache: {e}")


def lookup_cached_user(user_id, member_log_rows=None):
    """ค้นหาชื่อและรูปโปรไฟล์จาก UserCache และประวัติกลุ่มอื่นใน MemberLog"""
    if not user_id:
        return "", ""
    _ensure_user_cache_loaded()
    info = _user_cache.get(user_id)
    if info and info.get("name"):
        return info["name"], info.get("picture_url", "")

    if member_log_rows:
        for idx in range(len(member_log_rows) - 1, 0, -1):
            row = member_log_rows[idx]
            row_uid = row[4].strip() if len(row) > 4 and row[4] else ""
            row_name = row[3].strip() if len(row) > 3 and row[3] else ""
            row_pic = row[5].strip() if len(row) > 5 and row[5] else ""
            if row_uid == user_id and row_name and not row_name.startswith("ไม่ทราบชื่อ"):
                return row_name, row_pic

    return "", ""


def save_user_to_cache_async(user_id, display_name, picture_url=""):
    """บันทึกชื่อผู้ใช้ลงสมุดรายชื่อกลางแบบเบื้องหลัง (ถ้ายังไม่เคยบันทึก)"""
    if not user_id or not display_name or display_name.startswith("ไม่ทราบชื่อ"):
        return
    if _user_cache_loaded and user_id in _user_cache:
        return

    def _worker():
        try:
            _ensure_user_cache_loaded()
            with _user_cache_lock:
                if user_id in _user_cache:
                    return
                _user_cache[user_id] = {"name": display_name, "picture_url": picture_url or ""}
            sh = get_user_cache_sheet()
            sh.append_row([user_id, display_name, picture_url or "", get_th_time_str()])
            print(f"Cached user profile: {display_name} ({user_id})")
        except Exception as e:
            print(f"Error saving user to UserCache: {e}")

    threading.Thread(target=_worker, daemon=True).start()


def remember_group_users_async(group_id, user_ids):
    """แอบจำชื่อผู้ใช้จากกิจกรรมในกลุ่มแบบเบื้องหลัง ไม่กระทบงานหลัก"""
    if not group_id or not user_ids:
        return
    unique_ids = []
    for uid in user_ids:
        if uid and uid not in unique_ids:
            unique_ids.append(uid)
    if not unique_ids:
        return

    # ถ้าโหลด Cache แล้ว และรู้จักทุกคนในรายการแล้ว -> ข้ามทันที (0 ms)
    if _user_cache_loaded and all(uid in _user_cache or uid in _user_cache_pending for uid in unique_ids):
        return

    with _user_cache_lock:
        to_process = [
            uid for uid in unique_ids
            if (not _user_cache_loaded or uid not in _user_cache) and uid not in _user_cache_pending
        ]
        if not to_process:
            return
        for uid in to_process:
            _user_cache_pending.add(uid)

    def _worker():
        try:
            _ensure_user_cache_loaded()
            rows_to_append = []
            now_str = get_th_time_str()

            for uid in to_process:
                if uid in _user_cache:
                    continue
                try:
                    profile = line_bot_api.get_group_member_profile(group_id, uid)
                    display_name = (profile.display_name or "").strip()
                    picture_url = getattr(profile, 'picture_url', '') or ''
                    if display_name:
                        with _user_cache_lock:
                            if uid not in _user_cache:
                                _user_cache[uid] = {"name": display_name, "picture_url": picture_url}
                                rows_to_append.append([uid, display_name, picture_url, now_str])
                except Exception:
                    pass

            if rows_to_append:
                sh = get_user_cache_sheet()
                for row in rows_to_append:
                    sh.append_row(row)
                print(f"Auto-cached {len(rows_to_append)} user(s) from group {group_id}")
        except Exception as e:
            print(f"Error auto-caching group users: {e}")
        finally:
            with _user_cache_lock:
                for uid in to_process:
                    _user_cache_pending.discard(uid)

    threading.Thread(target=_worker, daemon=True).start()


def extract_mentioned_user_ids(message):
    """ดึง User ID ของคนที่ถูกแท็ก (@ชื่อ) ในข้อความ"""
    user_ids = []
    try:
        mention = getattr(message, 'mention', None)
        mentionees = getattr(mention, 'mentionees', None) if mention else None
        if mentionees:
            for m in mentionees:
                uid = getattr(m, 'user_id', '')
                if uid:
                    user_ids.append(uid)
    except Exception:
        pass
    return user_ids

def get_th_time_str():
    th_tz = datetime.timezone(datetime.timedelta(hours=7))
    return datetime.datetime.now(th_tz).strftime("%Y-%m-%d %H:%M:%S")

def send_telegram_alert(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = json.dumps({
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "disable_web_page_preview": True
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        print(f"Error sending Telegram alert: {e}")

def get_member_log_sheet():
    sh = get_or_create_worksheet(MEMBER_LOG_SHEET_NAME, headers=MEMBER_LOG_HEADERS)
    first_row = sh.row_values(1)
    if not first_row:
        sh.append_row(MEMBER_LOG_HEADERS)
    elif len(first_row) < len(MEMBER_LOG_HEADERS):
        for col_idx in range(len(first_row), len(MEMBER_LOG_HEADERS)):
            sh.update_cell(1, col_idx + 1, MEMBER_LOG_HEADERS[col_idx])
    return sh

def log_joined_members(group_id, members):
    joined_time = get_th_time_str()
    group_name = sync_group_name(group_id)

    try:
        sh = get_member_log_sheet()
        all_rows = sh.get_all_values()

        for member in members:
            user_id = getattr(member, 'user_id', '')
            if not user_id:
                continue

            # เช็กประวัติย้อนหลังในชีตจาก User ID
            same_group_count = 0
            other_group_count = 0
            for row in all_rows[1:]:
                row_group_id = row[2].strip() if len(row) > 2 and row[2] else ""
                row_user_id = row[4].strip() if len(row) > 4 and row[4] else ""
                if row_user_id == user_id:
                    if row_group_id == group_id:
                        same_group_count += 1
                    else:
                        other_group_count += 1

            if same_group_count > 0:
                status = f"⚠️ กลับเข้ามาซ้ำ (ครั้งที่ {same_group_count + 1})"
            elif other_group_count > 0:
                status = f"เข้ากลุ่มใหม่ (เคยมีประวัติกลุ่มอื่น {other_group_count} ครั้ง)"
            else:
                status = "เข้ากลุ่มใหม่"

            try:
                profile = line_bot_api.get_group_member_profile(group_id, user_id)
                display_name = profile.display_name or "ไม่ระบุชื่อ"
                picture_url = getattr(profile, 'picture_url', '') or ''
            except LineBotApiError as e:
                print(f"Cannot fetch profile for {user_id} in {group_id}: {e}")
                display_name = "ไม่ทราบชื่อ (ดึงข้อมูลไม่ได้)"
                picture_url = ""
            except Exception as e:
                print(f"Unexpected error fetching profile for {user_id}: {e}")
                display_name = "ไม่ทราบชื่อ (ดึงข้อมูลไม่ได้)"
                picture_url = ""

            new_row = [
                joined_time,
                group_name,
                group_id,
                display_name,
                user_id,
                picture_url,
                status,
                ""
            ]
            sh.append_row(new_row)
            all_rows.append(new_row)
            save_user_to_cache_async(user_id, display_name, picture_url)
            print(f"Logged joined member: {display_name} ({user_id}) in {group_name} [{status}]")

            if "กลับเข้ามาซ้ำ" in status:
                alert_header = f"🚨⚠️ [กลับเข้ามาซ้ำ!] [{BOT_LABEL}]"
            else:
                alert_header = f"🟢➡️ [เข้ากลุ่ม] [{BOT_LABEL}]"
            tg_msg = (
                f"{alert_header}\n"
                f"🏠 กลุ่ม: {group_name}\n"
                f"👤 ชื่อ LINE: {display_name}\n"
                f"🆔 User ID: {user_id}\n"
                f"📌 สถานะ: {status}\n"
                f"🕒 เวลา: {joined_time}"
            )
            if picture_url:
                tg_msg += f"\n🖼️ รูปโปรไฟล์: {picture_url}"
            send_telegram_alert(tg_msg)

    except Exception as e:
        print(f"Error logging joined members: {e}")

def log_left_members(group_id, members):
    left_time = get_th_time_str()
    group_name = sync_group_name(group_id)

    try:
        sh = get_member_log_sheet()
        all_rows = sh.get_all_values()

        for member in members:
            user_id = getattr(member, 'user_id', '')
            if not user_id:
                continue

            # หาแถวล่าสุดของ user_id นี้ในกลุ่มนี้ (ไล่จากล่างขึ้นบน)
            target_row_index = None
            previous_status = ""
            for idx in range(len(all_rows) - 1, 0, -1):
                row = all_rows[idx]
                row_group_id = row[2].strip() if len(row) > 2 and row[2] else ""
                row_user_id = row[4].strip() if len(row) > 4 and row[4] else ""
                row_left_time = row[7].strip() if len(row) > 7 and row[7] else ""
                if row_group_id == group_id and row_user_id == user_id and not row_left_time:
                    target_row_index = idx + 1  # Google Sheet แถวเริ่มที่ 1
                    previous_status = row[6].strip() if len(row) > 6 and row[6] else ""
                    break

            if target_row_index:
                if "กลับเข้ามาซ้ำ" in previous_status:
                    new_status = f"ออกจากกลุ่ม / โดนลบแล้ว (เดิม: {previous_status})"
                else:
                    new_status = "ออกจากกลุ่ม / โดนลบแล้ว"

                sh.update_cell(target_row_index, 7, new_status)
                sh.update_cell(target_row_index, 8, left_time)
                print(f"Updated left member: {user_id} in {group_name} at row {target_row_index}")
                left_display_name = all_rows[target_row_index - 1][3].strip() if len(all_rows[target_row_index - 1]) > 3 and all_rows[target_row_index - 1][3] else ""
                if not left_display_name or left_display_name.startswith("ไม่ทราบชื่อ"):
                    cached_name, cached_pic = lookup_cached_user(user_id, all_rows)
                    if cached_name:
                        left_display_name = cached_name
                        sh.update_cell(target_row_index, 4, cached_name)
                        if cached_pic:
                            sh.update_cell(target_row_index, 6, cached_pic)
                    else:
                        left_display_name = "ไม่ทราบชื่อ"
                if TELEGRAM_NOTIFY_ON_LEAVE:
                    send_telegram_alert(
                        f"🔴⬅️ [ออกจากกลุ่ม] [{BOT_LABEL}]\n"
                        f"🏠 กลุ่ม: {group_name}\n"
                        f"👤 ชื่อ LINE: {left_display_name}\n"
                        f"🆔 User ID: {user_id}\n"
                        f"📌 สถานะ: {new_status}\n"
                        f"🕒 เวลา: {left_time}"
                    )
            else:
                # กรณีเป็นคนที่อยู่ในกลุ่มก่อนเริ่มระบบบันทึก -> ค้นชื่อจากสมุดรายชื่อกลาง/กลุ่มอื่นก่อน
                cached_name, cached_pic = lookup_cached_user(user_id, all_rows)
                left_display_name = cached_name if cached_name else "ไม่ทราบชื่อ (เข้าก่อนเริ่มบันทึก)"
                new_row = [
                    "-",
                    group_name,
                    group_id,
                    left_display_name,
                    user_id,
                    cached_pic,
                    "ออกจากกลุ่ม / โดนลบแล้ว",
                    left_time
                ]
                sh.append_row(new_row)
                all_rows.append(new_row)
                print(f"Logged left member (no prior join record): {left_display_name} ({user_id}) in {group_name}")
                if TELEGRAM_NOTIFY_ON_LEAVE:
                    send_telegram_alert(
                        f"🔴⬅️ [ออกจากกลุ่ม] [{BOT_LABEL}]\n"
                        f"🏠 กลุ่ม: {group_name}\n"
                        f"👤 ชื่อ LINE: {left_display_name}\n"
                        f"🆔 User ID: {user_id}\n"
                        f"📌 สถานะ: ออกจากกลุ่ม / โดนลบแล้ว\n"
                        f"🕒 เวลา: {left_time}"
                    )

    except Exception as e:
        print(f"Error logging left members: {e}")

@handler.add(MemberJoinedEvent)
def handle_member_joined(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    members = event.joined.members if event.joined and event.joined.members else []
    if not members:
        return

    log_joined_members(group_id, members)

@handler.add(MemberLeftEvent)
def handle_member_left(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    members = event.left.members if event.left and event.left.members else []
    if not members:
        return

    log_left_members(group_id, members)

# ==========================================
# 🔥 ส่วนใหม่: จัดการไฟล์ (FileMessage) สำหรับนับสัญญา PDF
# ==========================================
@handler.add(MessageEvent, message=FileMessage)
def handle_file(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    sender_id = getattr(event.source, 'user_id', '')
    if sender_id:
        remember_group_users_async(group_id, [sender_id])

    file_name = event.message.file_name
    
    # 1. เช็คว่าเป็นไฟล์ PDF หรือไม่
    if not file_name.lower().endswith('.pdf'):
        return

    # 2. 🔥 เพิ่มการกรอง: ถ้าชื่อไฟล์มีคำเหล่านี้ ให้ข้ามทันที (ไม่นับ)
    ignore_keywords = ["IT4", "หนังสือให้ความยินยอม", "ขั้นตอนการส่งเคสของพาร์ทเนอร์", "โปรแกรมใหม่และรายละเอียดการสมัครDL+", "ร้านค้า","Statement","channel","STM"]
    for keyword in ignore_keywords:
        if keyword in file_name:
            print(f"Ignored file (Blacklist): {file_name}")
            return # จบการทำงาน ไม่ทำต่อ

    # ตัดชื่อไฟล์เอาเฉพาะชื่อคนทำสัญญา (แยกด้วย _ )
    if '_' in file_name:
        contract_name = file_name.split('_')[0].strip()
    else:
        # กรณีไม่มี _ ให้เอาชื่อไฟล์ทั้งหมดตัด .pdf ออก
        contract_name = os.path.splitext(file_name)[0].strip()

    group_id = event.source.group_id
    record_contract(group_id, contract_name)
    
# ==========================================
# ฟังก์ชันบันทึกยอดสัญญาและชื่อลูกค้า
# ==========================================
def record_contract(group_id, contract_name):
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    current_shop_name = sync_group_name(group_id)

    try:
        sh = get_worksheet('Log')
        all_rows = sh.get_all_values()
        
        found_row_index = None
        current_contract_count = 0
        existing_names = []
        
        for i, row in enumerate(all_rows[1:]): 
            if str(row[0]) == today_str and str(row[1]) == group_id:
                found_row_index = i + 2
                
                # อ่านยอดสัญญาปัจจุบัน (Column F -> index 5)
                try: current_contract_count = int(row[5]) if len(row) > 5 and row[5] else 0
                except: current_contract_count = 0
                
                # อ่านรายชื่อคนที่เคยส่งแล้ว (Column G -> index 6)
                try: 
                    raw_names = str(row[6]) if len(row) > 6 else ""
                    existing_names = [n.strip() for n in raw_names.split(',') if n.strip()]
                except: existing_names = []
                
                break
        
        # --- ตรวจสอบว่าชื่อนี้เคยนับไปหรือยัง (De-duplicate) ---
        if contract_name in existing_names:
            print(f"Duplicate contract ignored: {contract_name}")
            return # จบการทำงานทันที ถ้านับไปแล้ว

        # ถ้ายอมให้ผ่าน (ชื่อใหม่) -> เพิ่มชื่อลง list และ +1
        existing_names.append(contract_name)
        new_names_str = ",".join(existing_names)
        
        if found_row_index:
            # อัปเดตแถวเดิม: Col F (Count) และ Col G (NameList)
            sh.update_cell(found_row_index, 6, current_contract_count + 1)
            sh.update_cell(found_row_index, 7, new_names_str)
            print(f"Contract updated: {contract_name}")
        else:
            # สร้างแถวใหม่ (เรียง: Date, ID, Shop, Approve(0), Release(0), Contract(1), NameList)
            sh.append_row([today_str, group_id, current_shop_name, 0, 0, 1, new_names_str])
            print(f"New contract record: {contract_name}")

    except Exception as e:
        print(f"Error handling contract: {e}")


# ==========================================
# ส่วนจัดการข้อความ Text (นับอนุมัติ/ปล่อย)
# ==========================================
@handler.add(MessageEvent, message=TextMessage)
def handle_message(event):
    text = event.message.text.strip()
    
    if event.source.type != 'group':
        return

    group_id = event.source.group_id

    # แอบจำชื่อคนพิมพ์ + คนที่ถูกแท็ก (@) เก็บไว้ในสมุดรายชื่อกลางแบบเบื้องหลัง
    uids_to_remember = []
    sender_id = getattr(event.source, 'user_id', '')
    if sender_id:
        uids_to_remember.append(sender_id)
    uids_to_remember.extend(extract_mentioned_user_ids(event.message))
    if uids_to_remember:
        remember_group_users_async(group_id, uids_to_remember)
    
    # 🔥 จัดการเคส: "ปิดเคส"
    if text.startswith("ปิดเคส"):
        # กรองบรรทัดที่ว่างออกไป เพื่อป้องกันกรณีแอดมินเว้นบรรทัดพลาด
        lines = [line.strip() for line in text.split('\n') if line.strip()]
        # ฟอร์แมตคือ
        # 1. ปิดเคส
        # 2. ชื่อสาขา
        # 3. ชื่อลูกค้า
        if len(lines) >= 3:
            contract_name = lines[2]
            if contract_name:
                record_contract(group_id, contract_name)
        return # ให้จบการทำงานตรงนี้เลย ไม่ต้องเช็คคำอื่นต่อ

    today_str = datetime.date.today().strftime("%Y-%m-%d")

    msg_type = classify_message(text)

    if msg_type or text in ["สรุปยอด", "เช็คยอด", "ยอดวันนี้"]:
        current_shop_name = sync_group_name(group_id)

        if msg_type:
            try:
                sh = get_worksheet('Log')
                all_rows = sh.get_all_values()
                
                found_row_index = None
                current_approve = 0
                current_release = 0
                
                for i, row in enumerate(all_rows[1:]): 
                    if str(row[0]) == today_str and str(row[1]) == group_id:
                        found_row_index = i + 2
                        
                        if row[2] != current_shop_name:
                             sh.update_cell(found_row_index, 3, current_shop_name)

                        try: current_approve = int(row[3]) if row[3] else 0
                        except: current_approve = 0
                        try: current_release = int(row[4]) if row[4] else 0
                        except: current_release = 0
                        break
                
                if found_row_index:
                    if msg_type == 'approve':
                        sh.update_cell(found_row_index, 4, current_approve + 1)
                    elif msg_type == 'release':
                        sh.update_cell(found_row_index, 5, current_release + 1)
                else:
                    # สร้างแถวใหม่ (ระวังเรื่องจำนวนคอลัมน์ให้ครบ)
                    if msg_type == 'approve':
                        sh.append_row([today_str, group_id, current_shop_name, 1, 0, 0, ""])
                    elif msg_type == 'release':
                        sh.append_row([today_str, group_id, current_shop_name, 0, 1, 0, ""])

            except Exception as e:
                print(f"Error writing to sheet: {e}")

        elif text in ["สรุปยอด", "เช็คยอด", "ยอดวันนี้"]:
            try:
                sh = get_worksheet('Log')
                all_rows = sh.get_all_values()
                
                approve_count = 0
                release_count = 0
                contract_count = 0
                
                for row in all_rows[1:]:
                    if str(row[0]) == today_str and str(row[1]) == group_id:
                        try: approve_count = int(row[3]) if row[3] else 0
                        except: approve_count = 0
                        try: release_count = int(row[4]) if row[4] else 0
                        except: release_count = 0
                        # อ่านยอดสัญญาเพิ่ม
                        try: contract_count = int(row[5]) if len(row) > 5 and row[5] else 0
                        except: contract_count = 0
                        break
                
                msg = f"📊 สรุปยอดวันนี้ ({today_str})\n"
                msg += f"🏠 {current_shop_name}\n"
                msg += f"------------------\n"
                msg += f"✅ อนุมัติ: {approve_count} เคส\n"
                msg += f"📦 ปล่อยเครื่อง: {release_count} เครื่อง\n"
                msg += f"📝 สัญญา: {contract_count} ฉบับ"
                
                line_bot_api.reply_message(event.reply_token, TextSendMessage(text=msg))
            except:
                 line_bot_api.reply_message(event.reply_token, TextSendMessage(text="เกิดข้อผิดพลาดในการดึงข้อมูลครับ"))

@handler.default()
def handle_other_events(event):
    """แอบจำชื่อผู้ใช้ที่ส่งรูป/สติกเกอร์/วิดีโอ หรือกิจกรรมอื่นในกลุ่ม"""
    try:
        source = getattr(event, 'source', None)
        if getattr(source, 'type', '') == 'group':
            group_id = getattr(source, 'group_id', '')
            user_id = getattr(source, 'user_id', '')
            if group_id and user_id:
                remember_group_users_async(group_id, [user_id])
    except Exception as e:
        print(f"Error in default event user cache: {e}")


if __name__ == "__main__":
    app.run()
