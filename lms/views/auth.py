import re
import time
from collections import defaultdict, deque
from datetime import datetime

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from db import TRACKS, execute, nickname_taken, normalize_card, normalize_student_code, query
from security import (DEVICE_LABEL, LOCK_MINUTES, PW_LOCKED, SECOND_STEP_SECONDS, audit, confirm_password, authenticate, decrypt, device_kind, encrypt,
                      end_device, end_sessions, hash_password, login_failed, login_required, login_user, password_problem, start_second_step,
                      teacher_required, totp_match, totp_new_secret, verify_password)

bp = Blueprint("auth", __name__)

# IP 단위 시도 제한 (계정 잠금과 별도로, 아이디·가입 코드를 바꿔가며 시도하는 공격 대비)
_ip_attempts = defaultdict(deque)
# 종류: (기간 초, 최대 횟수). 가입은 학원 와이파이(IP 하나)에서 한 반이 한꺼번에 하므로 넉넉히 둔다 (운영자 결정 2026-12-08)
_LIMITS = {"login": (300, 20), "signup": (3600, 200), "erase": (3600, 10)}


def _ip_limited(ip, kind="login"):
    window, limit = _LIMITS[kind]
    now = time.monotonic()
    q = _ip_attempts[(kind, ip)]
    while q and now - q[0] > window:
        q.popleft()
    if len(q) >= limit:
        return True
    q.append(now)
    return False


def _safe_next(target):
    # 외부 사이트로의 리다이렉트(오픈 리다이렉트) 차단
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return None


_HOME = {"teacher": "teacher.dashboard", "assistant": "teacher.questions", "student": "student.home"}
# 로그인 후 next 로 돌아갈 수 있는 경로 (역할 밖의 화면으로 보내 403 이 나지 않게)
_NEXT_PREFIX = {"teacher": "/t/", "assistant": "/t/", "student": "/s/"}


def _home_for(user):
    return url_for(_HOME[user["role"]])


@bp.route("/")
def index():
    if g.user is None:
        return render_template("home.html")  # 로그인 전 첫 화면: 공지·Q&A·시험 분석·교재 구매 바로가기 (들어가면 로그인 필요)
    return redirect(_home_for(g.user))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(_home_for(g.user))
    if request.method == "POST":
        if _ip_limited(request.remote_addr or ""):
            flash("로그인을 너무 여러 번 시도했어요. 잠시 뒤에 다시 해 주세요.", "error")
            return render_template("login.html"), 429
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user, error = authenticate(username, password)
        if error:
            pending = query("SELECT password_hash FROM signup_requests WHERE student_no = ?", (username,), one=True)
            if pending and verify_password(pending["password_hash"], password):
                error = "가입 승인 대기 중이에요. 선생님이 승인하면 로그인할 수 있어요."
            return render_template("login.html", username=username, error=error)
        _ip_attempts[("login", request.remote_addr or "")].pop()   # 성공한 로그인은 세지 않는다 (학원 와이파이는 IP 하나를 같이 쓴다)
        nxt = _safe_next(request.args.get("next"))
        if nxt and not nxt.startswith(_NEXT_PREFIX[user["role"]]):
            nxt = None
        if start_second_step(user, "login", nxt):
            return redirect(url_for("auth.login_code"))
        return _finish_login(user, "login", nxt)
    kicked = session.pop("kicked", None)
    if kicked:
        flash(f"다른 {DEVICE_LABEL.get(kicked, '기기')}에서 로그인해 이 기기는 로그아웃됐어요.", "error")
    return render_template("login.html")


def _finish_login(user, action, nxt=None):
    login_user(user)
    g.user = query("SELECT * FROM users WHERE id = ?", (user["id"],), one=True)
    audit(action, f"user:{user['username']}")
    if user["must_change_pw"]:
        return redirect(url_for("auth.change_password"))
    return redirect(nxt or _home_for(user))


@bp.route("/login/code", methods=["GET", "POST"])
def login_code():
    """2단계 인증: 비밀번호(또는 Google)를 통과한 뒤 인증 앱의 6자리 번호를 받는다. 틀린 번호는 비밀번호 실패와 같이 세어 계정을 잠근다."""
    tf = session.get("tf")
    user = query("SELECT * FROM users WHERE id = ?", (tf["uid"],), one=True) if tf and time.time() - tf["at"] < SECOND_STEP_SECONDS else None
    if user is None or not user["totp_enc"] or user["disabled"]:
        session.pop("tf", None)
        return redirect(url_for("auth.login"))
    error = None
    if request.method == "POST":
        if _ip_limited(request.remote_addr or ""):
            flash("로그인을 너무 여러 번 시도했어요. 잠시 뒤에 다시 해 주세요.", "error")
            return render_template("login_code.html"), 429
        locked = bool(user["locked_until"] and datetime.fromisoformat(user["locked_until"]) > datetime.now())
        step = None if locked else totp_match(decrypt(user["totp_enc"]), request.form.get("code", ""), user["totp_last"])
        if step is None:
            if locked or login_failed(user):
                session.pop("tf", None)
                flash(f"로그인 시도가 너무 많아 잠겼어요. {LOCK_MINUTES}분 후 다시 해 주세요.", "error")
                return redirect(url_for("auth.login"))
            error = "인증 번호가 달라요."
        else:
            execute("UPDATE users SET totp_last = ?, failed_attempts = 0 WHERE id = ?", (step, user["id"]))
            _ip_attempts[("login", request.remote_addr or "")].pop()
            return _finish_login(user, "login_google" if tf["via"] == "google" else "login", tf.get("next"))
    return render_template("login_code.html", error=error)


@bp.route("/account/2fa", methods=["GET", "POST"])
@teacher_required
def two_factor():
    """강사 계정의 2단계 인증 켜기와 끄기. 켜는 중인 비밀 값은 암호화해 세션에 두고, 번호가 맞아야 저장한다."""
    back = redirect(url_for("auth.change_password") + "#twofa")
    act = request.form.get("do")
    if request.method == "POST" and act in ("start", "off"):
        if not (ok := confirm_password(request.form.get("password", ""))):
            flash(PW_LOCKED if ok is None else "비밀번호가 달라요.", "error")
            return back
    if act == "start" and not g.user["totp_enc"]:
        session["tf_new"] = encrypt(totp_new_secret())
        return redirect(url_for("auth.two_factor"))
    if act == "off" and g.user["totp_enc"]:
        if totp_match(decrypt(g.user["totp_enc"]), request.form.get("code", ""), g.user["totp_last"]) is None:
            flash("인증 번호가 달라요.", "error")
            return back
        execute("UPDATE users SET totp_enc = NULL, totp_last = 0 WHERE id = ?", (g.user["id"],))
        audit("two_factor_off")
        flash("2단계 인증을 껐어요.", "ok")
        return back
    secret = decrypt(session["tf_new"]) if session.get("tf_new") and not g.user["totp_enc"] else None
    if secret is None:
        return back
    if act == "on":
        step = totp_match(secret, request.form.get("code", ""))
        if step is None:
            flash("인증 번호가 달라요. 앱에 지금 나온 번호를 입력해 주세요.", "error")
        else:
            execute("UPDATE users SET totp_enc = ?, totp_last = ? WHERE id = ?", (session.pop("tf_new"), step, g.user["id"]))
            session["sv"] = end_sessions(g.user["id"])       # 다른 기기는 끊고 이 기기만 남긴다
            audit("two_factor_on")
            flash("2단계 인증을 켰어요. 다음 로그인부터 인증 번호를 입력해요.", "ok")
            return back
    from urllib.parse import quote
    uri = f"otpauth://totp/{quote('THedu LAB')}:{quote(g.user['username'])}?secret={secret}&issuer={quote('THedu LAB')}"
    return render_template("twofa.html", key=" ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), uri=uri)


@bp.route("/logout", methods=["POST"])
def logout():
    if g.user is not None:
        audit("logout")
        if g.user["role"] == "student":     # 학생은 이 종류의 기기만 끊는다 (폰에서 로그아웃해도 태블릿은 남는다)
            end_device(g.user["id"], session.get("dk") or device_kind())
        else:
            end_sessions(g.user["id"])       # 복사된 쿠키도 같이 끊는다 (다른 기기도 로그아웃된다)
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/password", methods=["GET", "POST"])
@login_required()
def change_password():
    if request.method == "POST":
        current = request.form.get("current", "")
        new = request.form.get("new", "")
        confirm = request.form.get("confirm", "")
        if not (ok := confirm_password(current)):
            flash(PW_LOCKED if ok is None else "현재 비밀번호가 달라요.", "error")
        elif new != confirm:
            flash("새 비밀번호가 일치하지 않습니다.", "error")
        elif new == current:
            flash("현재와 다른 비밀번호를 입력해 주세요.", "error")
        elif problem := password_problem(new):
            flash(problem, "error")
        else:
            execute("UPDATE users SET password_hash = ?, must_change_pw = 0 WHERE id = ?",
                    (hash_password(new), g.user["id"]))
            session["sv"] = end_sessions(g.user["id"])   # 다른 기기는 끊고 이 기기만 남긴다
            audit("password_changed")
            flash("비밀번호를 변경했어요.", "ok")
            return redirect(_home_for(g.user))
    return render_template("change_password.html")


# ---------- 학생 회원가입 (반 가입 코드 + 선생님 승인) ----------

_NAME = re.compile(r"^[가-힣A-Za-z ]{2,20}$")
_STUDENT_NO = re.compile(r"^[A-Za-z0-9-]{3,30}$")


LEGAL_DATE = "2026-11-26"   # 방침과 약관의 시행일. 내용을 바꾸면 같이 바꾼다


@bp.route("/privacy")
def privacy():
    return render_template("legal/privacy.html", legal_date=LEGAL_DATE)


@bp.route("/account-deletion", methods=["GET", "POST"])
def account_deletion():
    """계정 삭제 방법 안내 (로그인 없이 열린다. 앱 스토어의 '계정 삭제 주소'에 적는 곳).
    계정을 이미 지워 로그인할 수 없는 학생도 여기서 남은 기록의 삭제를 요청한다. 본인인지는 선생님이 확인한 뒤 지운다."""
    if request.method == "POST":
        if _ip_limited(request.remote_addr or "", "erase"):
            flash("요청이 너무 많아요. 1시간 뒤에 다시 해 주세요.", "error")
            return redirect(url_for("auth.account_deletion"))
        name, no = request.form.get("name", "").strip()[:20], request.form.get("student_no", "").strip()[:30]
        st = query("SELECT id FROM students WHERE name = ? AND student_no = ?", (name, no), one=True) if name and no else None
        if st:
            from views.student import ERASE_TITLE
            if not query("SELECT 1 FROM questions WHERE student_id = ? AND title = ? AND status = 'open'", (st["id"], ERASE_TITLE), one=True):
                qid = execute("INSERT INTO questions (student_id, title, body, qtype) VALUES (?, ?, ?, '행정문의')",
                              (st["id"], ERASE_TITLE, "로그인 없이 받은 요청이에요. 본인인지 확인한 뒤 남은 기록(성적, 출결, 질문, 사진)을 지워 주세요."))
                audit("erase_request", f"student:{st['id']} question:{qid} public", username=no)
                from views.pwa import notify_staff
                notify_staff("개인정보 삭제 요청", name, url_for("teacher.question_detail", qid=qid))
        flash("요청을 받았어요. 본인 확인 뒤 지워요.", "ok")           # 이름과 아이디가 맞는지는 화면에 알려 주지 않는다
        return redirect(url_for("auth.account_deletion"))
    return render_template("legal/account_deletion.html")


@bp.app_context_processor
def _blocked_count():
    def blocked_count():
        if not g.get("user") or not g.user["student_id"]:
            return 0
        return query("SELECT COUNT(*) AS n FROM question_blocks WHERE student_id = ?", (g.user["student_id"],), one=True)["n"]
    return {"blocked_count": blocked_count}


@bp.route("/terms")
def terms():
    return render_template("legal/terms.html", legal_date=LEGAL_DATE)


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user is not None:
        return redirect(_home_for(g.user))
    from google_auth import google_enabled, signup_identity
    form = {k: request.form.get(k, "").strip() for k in ("code", "name", "student_no")}
    # 먼저 단과/재종을 고른다. 단과는 RFID 카드 번호가 아이디, 재종은 자유 아이디
    track = request.values.get("track", "")
    track = track if track in TRACKS else ""
    if track == "단과":
        form["student_no"] = normalize_card(form["student_no"]) or form["student_no"]
    # Google 확인은 필수가 아니다(앱 안에서는 Google 로그인이 막힌다). 먼저 하고 온 학생은 계정에 연결만 한다
    gid = signup_identity() if google_enabled() else None
    if request.method == "POST":
        if _ip_limited(request.remote_addr or "", "signup"):
            flash("가입을 너무 여러 번 시도했어요. 1시간 뒤에 다시 해 주세요.", "error")
            return render_template("signup.html", form=form, track=track), 429
        password = request.form.get("password", "")
        code = normalize_student_code(form["code"])
        sc = query("""SELECT sc.*, c.name AS class_name, c.track FROM student_codes sc JOIN classes c ON c.id = sc.class_id
                      WHERE sc.code = ? AND c.archived = 0""", (code,), one=True) if code else None
        # 틀린 칸 바로 아래에 알려 준다 (위쪽 알림창 대신 인라인 에러)
        error, field = None, None
        if not track:
            error, field = "단과와 재종 중 하나를 선택해 주세요.", "track"
        elif sc is None:
            error, field = "학생코드가 맞지 않아요. 받은 코드를 다시 확인해 주세요.", "code"
        elif sc["student_id"]:
            error, field = "이미 가입에 사용한 코드예요. 착오라면 선생님에게 알려 주세요.", "code"
        elif sc["track"] != track:
            error, field = f"이 학생코드는 {sc['track']} 반 코드예요. 위에서 {sc['track']}을 선택해 주세요.", "code"
        elif not _NAME.match(form["name"]):
            error, field = "이름은 한글이나 영문 2~20자로 입력해 주세요.", "name"
        elif track == "단과" and not normalize_card(form["student_no"]):
            error, field = "카드 번호는 카드에 적힌 숫자(또는 영문 A~F 섞인 번호) 4~20자예요.", "student_no"
        elif track == "재종" and not _STUDENT_NO.match(form["student_no"]):
            error, field = "아이디는 영문, 숫자, - 로 3~30자예요.", "student_no"
        elif problem := password_problem(password):
            error, field = problem, "password"
        elif password != request.form.get("confirm", ""):
            error, field = "비밀번호가 일치하지 않습니다.", "confirm"
        elif request.form.get("consent") != "1":
            error, field = "개인정보 수집 및 이용에 동의해야 가입할 수 있습니다.", "consent"
        elif request.form.get("consent_parent") != "1":
            error, field = "학부모 안내에 동의해야 가입할 수 있습니다.", "consent_parent"
        elif query("SELECT 1 FROM users WHERE username = ?", (form["student_no"],), one=True):
            error, field = ("이미 등록된 카드예요. 카드를 잘못 받았다면 조교 선생님에게 알려 주세요." if track == "단과"
                            else "이미 사용 중인 아이디예요. 다른 아이디를 입력해 주세요."), "student_no"
        elif (roster := query("SELECT * FROM students WHERE student_no = ?", (form["student_no"],), one=True)) and \
                (roster["class_id"] != sc["class_id"] or not roster["active"]):
            error, field = "이미 사용 중인 아이디예요. 다른 아이디를 입력해 주세요.", "student_no"
        elif roster and roster["name"].replace(" ", "") != form["name"].replace(" ", ""):
            # 명단에 미리 있는 아이디는 이름이 같아야 이어진다 (같은 반 학생이 남의 명단을 차지하지 못하게)
            error, field = "명단의 이름과 달라요. 선생님에게 알려 주세요.", "name"
        elif gid and query("SELECT 1 FROM users WHERE google_sub = ?", (gid["sub"],), one=True):
            error = "이 Google 계정은 이미 가입돼 있어요. 로그인해 주세요."
        if error:
            if sc is None:
                audit("signup_code_failed", f"code:{code[:4]}")
            if field is None:
                flash(error, "error")
            return render_template("signup.html", form=form, gid=gid, errors={field: error} if field else {}, track=track)
        # 코드가 맞으면 승인 없이 바로 계정을 만든다 (코드 = 본인 확인)
        from nickname import generate_nickname
        roster = query("SELECT * FROM students WHERE student_no = ? AND class_id = ?", (form["student_no"], sc["class_id"]), one=True)
        if roster:                                   # 선생님이 미리 넣어 둔 명단과 연결
            sid = roster["id"]
        else:
            sid = execute("INSERT INTO students (class_id, name, student_no) VALUES (?, ?, ?)",
                          (sc["class_id"], form["name"], form["student_no"]))
        uid = execute("""INSERT INTO users (role, username, nickname, password_hash, student_id, google_sub, google_email, need_diag)
                         VALUES ('student', ?, ?, ?, ?, ?, ?, 2)""",
                      (form["student_no"], generate_nickname(nickname_taken), hash_password(password), sid,
                       gid["sub"] if gid else None, gid["email"] if gid else None))
        execute("UPDATE student_codes SET student_id = ?, used_at = datetime('now', 'localtime') WHERE id = ?", (sid, sc["id"]))
        session.pop("g_signup", None)
        audit("signup_code", f"student:{sid} class:{sc['class_id']} consent:{datetime.now().isoformat(timespec='seconds')} parent_notice:1",
              username=form["student_no"])
        user = query("SELECT * FROM users WHERE id = ?", (uid,), one=True)
        login_user(user)
        g.user = user
        flash(f"{sc['class_name']} 가입 완료", "ok")
        return redirect(_home_for(user))
    return render_template("signup.html", form=form, gid=gid, errors={}, track=track)
