"""인증, 권한, 암호화, 업로드 검증, 감사 로그."""
import base64
import hashlib
import hmac
import json
import functools
import io
import os
import secrets
import string
import struct
import time
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, flash, g, redirect, request, session, url_for
from PIL import Image, ImageOps

from db import execute, query

_ph = PasswordHasher()  # argon2id

MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
MIN_PASSWORD_LEN = 10
STAFF_SESSION_HOURS = 8   # 선생님과 조교는 로그인 뒤 이 시간이 지나면 다시 로그인한다


# ---------- 비밀번호 ----------

def hash_password(pw):
    return _ph.hash(pw)


def verify_password(stored_hash, pw):
    try:
        return _ph.verify(stored_hash, pw)
    except (VerifyMismatchError, InvalidHashError):
        return False


# 계정이 없을 때도 같은 시간을 쓰도록 하는 더미 해시 (사용자 존재 여부 노출 방지)
_DUMMY_HASH = _ph.hash(secrets.token_urlsafe(16))


def password_problem(pw):
    """비밀번호 정책 위반 사유를 반환 (없으면 None)."""
    if len(pw) < MIN_PASSWORD_LEN:
        return f"비밀번호는 {MIN_PASSWORD_LEN}자 이상이어야 해요."
    kinds = sum([
        any(c.isalpha() for c in pw),
        any(c.isdigit() for c in pw),
        any(not c.isalnum() for c in pw),
    ])
    if kinds < 2:
        return "영문, 숫자, 특수문자 중 2종류 이상을 섞어 주세요."
    return None


def generate_temp_password(length=12):
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isdigit() for c in pw) and any(c.isalpha() for c in pw):
            return pw


def confirm_password(password):
    """로그인한 사람의 비밀번호 다시 확인(비밀번호 변경, 계정 삭제). 맞으면 True, 틀리면 False,
    LOCK_MINUTES 분 안에 MAX_FAILED_LOGINS 번 틀렸으면 None(그동안은 맞아도 받지 않는다).
    훔친 세션으로 비밀번호를 끝없이 대입하는 것을 막는다."""
    # ponytail: 프로세스 안 메모리에 센다(서버는 프로세스 하나). 프로세스를 늘리면 users 표의 칸으로 옮긴다
    now, book = datetime.now(), current_app.extensions.setdefault("pw_fails", {})
    fails = [t for t in book.get(g.user["id"], []) if now - t < timedelta(minutes=LOCK_MINUTES)]
    if len(fails) >= MAX_FAILED_LOGINS:
        return None
    if verify_password(g.user["password_hash"], password):
        book.pop(g.user["id"], None)
        return True
    book[g.user["id"]] = fails + [now]
    audit("password_confirm_failed")
    return False


PW_LOCKED = f"여러 번 틀렸어요. {LOCK_MINUTES}분 뒤에 다시 해 주세요."


# ---------- 2단계 인증: 인증 앱의 6자리 번호 (TOTP, RFC 6238). 강사 계정에서 켠다 ----------
TOTP_STEP = 30          # 번호가 바뀌는 간격(초)
SECOND_STEP_SECONDS = 300   # 비밀번호를 맞힌 뒤 번호를 넣을 수 있는 시간


def totp_new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp_at(secret, counter):
    digest = hmac.new(base64.b32decode(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    o = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[o:o + 4])[0] & 0x7FFFFFFF) % 1000000:06d}"


def totp_match(secret, code, after=0):
    """맞으면 그 시간 칸의 번호, 아니면 None. 시계가 어긋난 폰을 위해 앞뒤 한 칸(30초)까지 받는다.
    after 이하의 칸은 받지 않는다(어깨너머로 본 번호를 바로 다시 쓰지 못하게)."""
    code = "".join(ch for ch in str(code) if ch.isdigit())
    now = int(time.time()) // TOTP_STEP
    try:
        return next((c for c in (now, now - 1, now + 1) if c > after and hmac.compare_digest(totp_at(secret, c), code)), None)
    except (ValueError, TypeError):      # 키가 틀려 비밀 값을 못 읽은 경우
        return None


def start_second_step(user, via="login", nxt=None):
    """2단계 인증을 켠 계정이면 로그인시키지 않고 번호를 기다리는 상태로 둔다. 그랬으면 True."""
    if not user["totp_enc"]:
        return False
    session.clear()
    session["tf"] = {"uid": user["id"], "at": time.time(), "via": via, "next": nxt}
    return True


def login_failed(user):
    """틀린 시도를 센다. MAX_FAILED_LOGINS 번이면 LOCK_MINUTES 분 잠근다. 잠갔으면 True."""
    attempts = user["failed_attempts"] + 1
    locked = None
    if attempts >= MAX_FAILED_LOGINS:
        locked = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")
        attempts = 0
    execute("UPDATE users SET failed_attempts = ?, locked_until = ? WHERE id = ?", (attempts, locked, user["id"]))
    audit("login_failed", f"user:{user['username']}", user_id=user["id"], username=user["username"])
    return locked is not None


def authenticate(username, password):
    """(user_row, error_message) 반환. 계정 잠금과 실패 횟수를 관리한다."""
    user = query("SELECT * FROM users WHERE username = ?", (username,), one=True)
    if user is None:
        verify_password(_DUMMY_HASH, password)
        return None, "아이디나 비밀번호가 달라요."

    now = datetime.now()
    if user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > now:
        return None, f"로그인 시도가 너무 많아 잠겼어요. {LOCK_MINUTES}분 후 다시 해 주세요."

    if not verify_password(user["password_hash"], password):
        login_failed(user)
        return None, "아이디나 비밀번호가 달라요."

    if user["disabled"]:
        audit("login_disabled", f"user:{username}", user_id=user["id"], username=username)
        return None, "사용이 중지된 계정이에요. 선생님에게 문의해 주세요."

    if _ph.check_needs_rehash(user["password_hash"]):
        execute("UPDATE users SET password_hash = ? WHERE id = ?",
                (hash_password(password), user["id"]))
    execute("UPDATE users SET failed_attempts = 0, locked_until = NULL, last_login_at = ? WHERE id = ?",
            (now.isoformat(timespec="seconds"), user["id"]))
    return user, None


# ---------- 화면에 보이는 이름 ----------
# 학생은 닉네임, 조교·선생님은 본명 + 앞에 작은 캡션
ROLE_CAPTION = {"assistant": "조교", "teacher": "선생님"}
_ROLE_FALLBACK = {"assistant": "조교", "teacher": "정태혁"}   # 본명을 비워 둔 계정


def shown_name(row):
    role = row["role"] if "role" in row.keys() else "student"
    if role in ROLE_CAPTION:
        return (row["display_name"] or "").strip() or _ROLE_FALLBACK[role]
    return row["nickname"] or "익명"


def role_caption(row):
    return ROLE_CAPTION.get(row["role"] if "role" in row.keys() else "student")


# ---------- 세션 / 권한 ----------

def login_user(user):
    session.clear()  # 세션 고정 공격 방지
    session.permanent = True
    session["uid"] = user["id"]
    session["role"] = user["role"]
    session["last_seen"] = datetime.now().isoformat(timespec="seconds")
    session["entered"] = 1  # 로그인 직후 첫 화면에서 한 번만 '입장' 연출
    session["login_at"] = session["last_seen"]
    session["sv"] = user["session_version"] or 0
    if user["delete_at"]:                                # 삭제 유예 중에 다시 로그인하면 삭제를 취소한다
        execute("UPDATE users SET delete_at = NULL WHERE id = ?", (user["id"],))
        flash("계정 삭제를 취소했어요.", "ok")
    # 학생 계정은 기기 종류마다 한 대만(폰 1, 태블릿 1, PC 1): 같은 종류로 새로 로그인하면 먼저 로그인한 기기가 끊긴다.
    # 선생님과 조교는 여러 기기를 같이 쓰므로 묶지 않는다
    if user["role"] == "student":
        session["dk"] = device_kind()
        session["dsv"] = end_device(user["id"], session["dk"])


DEVICE_LABEL = {"phone": "폰", "tablet": "태블릿", "pc": "PC"}


def device_kind(ua=None):
    """로그인한 기기의 종류. 브라우저가 알려 주는 값이라 완전하지 않다:
    아이패드의 사파리는 자기를 맥이라고 알려서 PC 로 잡히고, '데스크톱 모드'를 켠 폰도 PC 로 잡힌다."""
    ua = request.user_agent.string if ua is None else ua
    if "iPad" in ua or "Tablet" in ua or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    if "Mobi" in ua or "iPhone" in ua or "iPod" in ua or "Android" in ua:
        return "phone"
    return "pc"


def end_device(uid, kind):
    """이 계정으로 로그인해 둔 같은 종류의 기기를 끊는다. 새 버전을 돌려준다."""
    row = query("SELECT device_sv FROM users WHERE id = ?", (uid,), one=True)
    sv = json.loads(row["device_sv"] or "{}")
    sv[kind] = sv.get(kind, 0) + 1
    execute("UPDATE users SET device_sv = ? WHERE id = ?", (json.dumps(sv), uid))
    return sv[kind]


def end_sessions(uid):
    """이 계정으로 로그인해 둔 모든 기기를 끊는다(로그아웃, 비밀번호 변경과 초기화). 새 버전을 돌려준다."""
    execute("UPDATE users SET session_version = COALESCE(session_version, 0) + 1 WHERE id = ?", (uid,))
    return query("SELECT session_version FROM users WHERE id = ?", (uid,), one=True)["session_version"]


DELETE_GRACE_DAYS = 7
AUDIT_KEEP_YEARS = 3     # 접근 기록 보관 기한 (운영자 결정 2026-12-08). 지나면 purge_deleted 가 지운다
_purged = [None]


def purge_deleted():
    """계정 삭제를 누르고 유예 기간이 지난 학생 계정을 지운다. 로그인 계정과 앱 활동만 지워지고(ON DELETE CASCADE)
    성적, 출결, 올린 질문은 학원 기록으로 남는다. 가입 코드는 다시 쓸 수 있게 풀어 준다.
    보관 기한이 지난 접근 기록도 여기서 지운다."""
    now = datetime.now().isoformat(timespec="seconds")
    for u in query("SELECT id, username, student_id FROM users WHERE delete_at IS NOT NULL AND delete_at <= ?", (now,)):
        execute("UPDATE student_codes SET student_id = NULL, used_at = NULL WHERE student_id = ?", (u["student_id"],))
        execute("DELETE FROM question_blocks WHERE student_id = ?", (u["student_id"],))
        execute("DELETE FROM users WHERE id = ?", (u["id"],))
        audit("account_purge", f"student:{u['student_id']}", username=u["username"])
    execute("DELETE FROM audit_log WHERE created_at < datetime('now', 'localtime', ?)", (f"-{AUDIT_KEEP_YEARS} years",))


def load_current_user():
    g.user = None
    hour = datetime.now().strftime("%Y%m%d%H")
    if _purged[0] != hour:      # ponytail: 요청이 올 때 한 시간에 한 번 돈다. 접속이 없는 동안은 밀리므로 정각에 지워야 하면 cron 으로 옮긴다
        _purged[0] = hour
        purge_deleted()
    uid = session.get("uid")
    if uid is None:
        return
    last_seen = session.get("last_seen")
    idle = timedelta(minutes=current_app.config["IDLE_TIMEOUT_MINUTES"])
    if not last_seen or datetime.fromisoformat(last_seen) + idle < datetime.now():
        session.clear()
        return
    user = query("SELECT * FROM users WHERE id = ?", (uid,), one=True)
    if user is None or user["role"] != session.get("role") or user["disabled"]:
        session.clear()
        return
    # sv 가 없는 쿠키는 이 검사를 넣기 전에 로그인한 선생님과 조교의 것이다(그때 버전은 0)
    if session.get("sv", 0) != (user["session_version"] or 0):
        session.clear()
        if user["role"] == "student":
            session["kicked"] = True  # 로그인 화면에서 "다른 기기에서 로그인" 안내
        return
    if user["role"] == "student":
        cur = json.loads(user["device_sv"] or "{}")
        kind = session.get("dk")
        if kind is None:                       # 이 검사를 넣기 전에 로그인한 쿠키: 지금 기기의 종류로 붙여 둔다
            kind = session["dk"] = device_kind()
            session["dsv"] = cur.get(kind, 0)
        elif session.get("dsv", 0) != cur.get(kind, 0):
            session.clear()
            session["kicked"] = kind           # 로그인 화면에서 "다른 폰에서 로그인" 안내
            return
    if user["role"] != "student":
        started = datetime.fromisoformat(session.setdefault("login_at", last_seen))
        if started + timedelta(hours=STAFF_SESSION_HOURS) < datetime.now():
            session.clear()
            return
    session["last_seen"] = datetime.now().isoformat(timespec="seconds")
    g.user = user
    if user["role"] == "student":                           # 접속한 날을 하루에 한 번만 적는다 (연속 접속 일수)
        today = datetime.now().date().isoformat()
        if session.get("vd") != today:
            execute("INSERT OR IGNORE INTO visit_days (user_id, day) VALUES (?, ?)", (user["id"], today))
            session["vd"] = today


def login_required(role=None):
    """role: 허용할 역할 하나(문자열) 또는 여러 개(튜플). None 이면 로그인만 확인."""
    roles = (role,) if isinstance(role, str) else role

    def decorator(view):
        @functools.wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                return redirect(url_for("auth.login", next=request.path))
            if g.user["must_change_pw"] and request.endpoint != "auth.change_password":
                return redirect(url_for("auth.change_password"))
            # 비밀번호 바꾸기 화면은 아래 문에서 뺀다. 선생님이 발급한 계정은 임시 비밀번호와 설문이 함께 걸려 있어, 빼지 않으면 두 문이 서로 넘긴다
            # 새로 가입한 학생은 기본 설문(basic.py)과 시험지 유형 진단(diag.py)을 한 번 마쳐야 다른 화면을 연다. 탈퇴는 막지 않는다
            # (가입부터 거치는 옛 테스트들은 이 문을 끈 채로 돈다. tests/test_diag.py 만 DIAG_GATE 로 켠다)
            if (g.user["need_diag"] and g.user["role"] == "student" and current_app.config.get("DIAG_GATE", not current_app.testing)
                    and request.endpoint not in ("study.diag", "study.basic", "auth.change_password") and request.path != "/account-delete"):
                return redirect(url_for("study.diag"))
            if roles and g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


teacher_required = login_required("teacher")
staff_required = login_required(("teacher", "assistant"))  # 질문답변처럼 조교도 하는 일
student_required = login_required("student")


def member_required(view):
    """학생·조교·선생님 모두 (소도시 명상 공간처럼 함께 쓰는 곳)."""
    return login_required(("student", "teacher", "assistant"))(view)


def teacher_only():
    """조교도 볼 수 있는 화면에서, 바꾸는 일(POST)은 선생님만."""
    if g.user is None or g.user["role"] != "teacher":
        abort(403)


# ---------- 필드 암호화 ----------

def _fernet():
    return Fernet(current_app.config["FIELD_ENCRYPTION_KEY"])


def encrypt(text):
    if not text:
        return None
    return _fernet().encrypt(text.encode("utf-8")).decode("ascii")


DECRYPT_FAILED = "[복호화 실패: 암호화 키를 확인하세요]"


def decrypt(token):
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode("ascii")).decode("utf-8")
    except InvalidToken:
        return DECRYPT_FAILED


def reencrypt(text, old_token):
    """수정 화면에서 돌아온 값을 암호화한다. 키가 틀려 못 읽은 칸은 원래 암호문을 그대로 둔다."""
    return old_token if text == DECRYPT_FAILED else encrypt(text)


# ---------- 업로드 검증 ----------

# 확장자 -> (MIME, 파일 시그니처 목록)
ALLOWED_UPLOADS = {
    "pdf":  ("application/pdf", [b"%PDF-"]),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", [b"PK\x03\x04"]),
    "ppt":  ("application/vnd.ms-powerpoint", [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"]),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", [b"PK\x03\x04"]),
    "hwp":  ("application/x-hwp", [b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"]),
    "png":  ("image/png", [b"\x89PNG\r\n\x1a\n"]),
    "jpg":  ("image/jpeg", [b"\xff\xd8\xff"]),
    "jpeg": ("image/jpeg", [b"\xff\xd8\xff"]),
}
IMAGE_EXTS = {"png", "jpg", "jpeg"}
_PIL_FORMAT = {"png": "PNG", "jpg": "JPEG", "jpeg": "JPEG"}


def _clean_image(data, ext):
    """사진을 다시 저장해 촬영 위치와 기기 정보(EXIF)를 뺀다. 방향은 먼저 적용한다. 사진이 아니면 ValueError."""
    try:
        img = Image.open(io.BytesIO(data))
        if img.format != _PIL_FORMAT[ext]:
            raise ValueError
        img = ImageOps.exif_transpose(img)
        out = io.BytesIO()
        if ext == "png":
            img.save(out, "PNG")
        else:
            img.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:  # noqa: BLE001 (깨진 사진, 너무 큰 사진, 다른 형식 모두 같은 안내)
        raise ValueError("파일 형식이 달라요.") from None


def save_upload(file_storage, allowed_exts):
    """검증 후 저장하고 files.id 반환. 실패 시 ValueError."""
    original = (file_storage.filename or "").strip()
    if not original:
        raise ValueError("파일을 선택해 주세요.")
    ext = original.rsplit(".", 1)[-1].lower() if "." in original else ""
    if ext not in allowed_exts or ext not in ALLOWED_UPLOADS:
        raise ValueError(f"허용되지 않는 파일 형식이에요. ({', '.join(sorted(allowed_exts))})")

    data = file_storage.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise ValueError("파일이 너무 커요.")
    if not data:
        raise ValueError("빈 파일이에요. 다른 파일을 선택해 주세요.")
    mime, signatures = ALLOWED_UPLOADS[ext]
    if not any(data.startswith(sig) for sig in signatures):
        raise ValueError("파일 형식이 달라요.")
    if ext in IMAGE_EXTS:
        data = _clean_image(data, ext)

    stored = secrets.token_hex(16)
    path = os.path.join(current_app.config["UPLOAD_DIR"], stored)
    with open(path, "wb") as fh:
        fh.write(data)
    # 원본 파일명은 표시용으로만 사용 (경로 문자 제거)
    safe_original = os.path.basename(original.replace("\\", "/"))[:200]
    return execute(
        "INSERT INTO files (stored_name, original_name, mime, size, owner_id) VALUES (?, ?, ?, ?, ?)",
        (stored, safe_original, mime, len(data), g.user["id"]),
    )


def delete_file(file_id):
    row = query("SELECT stored_name FROM files WHERE id = ?", (file_id,), one=True)
    if row is None:
        return
    path = os.path.join(current_app.config["UPLOAD_DIR"], row["stored_name"])
    if os.path.exists(path):
        os.remove(path)
    execute("DELETE FROM files WHERE id = ?", (file_id,))


# ---------- 감사 로그 ----------

def audit(action, target="", user_id=None, username=None):
    user = getattr(g, "user", None)
    if user is not None and user_id is None:
        user_id, username = user["id"], user["username"]
    execute(
        "INSERT INTO audit_log (user_id, username, action, target, ip) VALUES (?, ?, ?, ?, ?)",
        (user_id, username, action, target, request.remote_addr or ""),
    )
