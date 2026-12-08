"""강사 화면: 반, 학생, 시험/성적, 학습 메모, 질문답변, 공지, 자료."""
import csv
import io
import math
import re
from datetime import date

from flask import (Blueprint, Response, abort, flash, g, redirect, render_template, request,
                   session, url_for)

from content import NOTICE_TAGS, QUESTION_TYPES, VIDEO_HOSTS, validate_https_url
from taskkit import UNITS
from db import (execute, get_db, join_code_taken, new_join_code, new_student_code, nickname_taken,
                normalize_student_code, query)
from engagement import streak_info
from nickname import generate_nickname
from views.student import question_thread
from security import (audit, decrypt, delete_file, encrypt, generate_temp_password,
                      hash_password, reencrypt, save_upload, staff_required, teacher_required)

bp = Blueprint("teacher", __name__, url_prefix="/t")

PAGE_SIZE = 25
MATERIAL_EXTS = {"pdf", "pptx", "ppt", "docx", "hwp", "png", "jpg", "jpeg"}
NOTE_CATEGORIES = ["학습", "상담", "성적", "생활", "기타"]


# ---------- 공통 헬퍼 ----------

def _get_class(cid):
    row = query("SELECT * FROM classes WHERE id = ?", (cid,), one=True)
    if row is None:
        abort(404)
    return row


def _get_student(sid):
    row = query("""SELECT s.*, c.name AS class_name FROM students s
                   JOIN classes c ON c.id = s.class_id WHERE s.id = ?""", (sid,), one=True)
    if row is None:
        abort(404)
    return row


def _text(name, max_len=200, required=True):
    value = request.form.get(name, "").strip()
    if required and not value:
        raise ValueError("필수 항목을 입력해 주세요.")
    if len(value) > max_len:
        raise ValueError(f"입력이 너무 길어요. (최대 {max_len}자)")
    return value


def _page():
    try:
        return max(1, int(request.args.get("page", 1)))
    except ValueError:
        return 1


def _csv_cell(value):
    # 엑셀 수식 주입(CSV injection) 방지
    s = "" if value is None else str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def _csv_response(filename, header, rows):
    buf = io.StringIO()
    buf.write("﻿")  # 엑셀에서 한글이 깨지지 않도록 BOM
    writer = csv.writer(buf)
    writer.writerow(header)
    for r in rows:
        writer.writerow([_csv_cell(v) for v in r])
    return Response(buf.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}",
                             "Cache-Control": "no-store"})


def _score_chart(points):
    """성적 추이(백분율)를 인라인 SVG 용 좌표로 변환."""
    if not points:
        return None
    w, h, pad = 600, 160, 24
    n = len(points)
    coords = []
    for i, p in enumerate(points):
        x = pad + (w - 2 * pad) * (i / (n - 1) if n > 1 else 0.5)
        y = pad + (h - 2 * pad) * (1 - p["pct"] / 100)
        coords.append({"x": round(x, 1), "y": round(y, 1), **p})
    return {"w": w, "h": h, "pad": pad, "coords": coords,
            "polyline": " ".join(f"{c['x']},{c['y']}" for c in coords)}


# ---------- 대시보드 ----------

@bp.route("/")
@staff_required
def dashboard():
    stats = query("""SELECT
        (SELECT COUNT(*) FROM classes WHERE archived = 0 AND is_test = 0) AS classes,
        (SELECT COUNT(*) FROM students s JOIN classes c ON c.id = s.class_id
           WHERE s.active = 1 AND c.archived = 0 AND c.is_test = 0) AS students,
        (SELECT COUNT(*) FROM questions WHERE status = 'open' AND qtype = '학습질문') AS open_questions,
        (SELECT COUNT(DISTINCT r.mock_id) FROM exam_results r JOIN mocks m ON m.id = r.mock_id JOIN books b ON b.id = m.book_id
           WHERE b.is_practice = 0) AS exams""", one=True)
    classes = query("""SELECT c.*, COUNT(s.id) AS student_count FROM classes c
                       LEFT JOIN students s ON s.class_id = c.id AND s.active = 1
                       WHERE c.archived = 0 AND c.is_test = 0 GROUP BY c.id ORDER BY c.name""")
    open_questions = query("""SELECT q.id, q.title, q.created_at, s.name, c.name AS class_name
                              FROM questions q JOIN students s ON s.id = q.student_id
                              JOIN classes c ON c.id = s.class_id
                              WHERE q.status = 'open' AND q.qtype = '학습질문' ORDER BY q.created_at LIMIT 10""")
    recent_exams = query("""SELECT m.id, b.title || ' ' || m.round_no || '회' AS name, m.exam_date, m.full_score AS max_score,
                              COUNT(r.id) AS n, ROUND(AVG(r.score), 1) AS avg
                            FROM mocks m JOIN books b ON b.id = m.book_id JOIN exam_results r ON r.mock_id = m.id
                            WHERE b.is_practice = 0 GROUP BY m.id ORDER BY m.exam_date DESC, m.id DESC LIMIT 8""")
    sess_sql = """SELECT s.id, s.day, s.status, c.name AS class_name, t.starts, t.ends, t.hall, t.room,
                         (SELECT COUNT(*) FROM students x WHERE x.class_id = c.id AND x.active = 1) AS roster,
                         (SELECT COUNT(*) FROM session_students ss WHERE ss.session_id = s.id AND ss.state != '') AS checked,
                         (SELECT COUNT(*) FROM session_students ss WHERE ss.session_id = s.id AND ss.state IN ('출석', '지각', '조퇴')) AS present
                  FROM sessions s JOIN classes c ON c.id = s.class_id JOIN timetable t ON t.id = s.slot_id """
    today_sessions = query(sess_sql + "WHERE s.day = date('now', 'localtime') ORDER BY t.starts")
    # 오늘 수업이 없으면 가장 최근 수업 날의 것을 보여 준다 (출석부로 바로 갈 수 있게)
    last_sessions = [] if today_sessions else query(
        sess_sql + "WHERE s.day = (SELECT MAX(day) FROM sessions WHERE day < date('now', 'localtime')) ORDER BY t.starts")
    return render_template("teacher/dashboard.html", stats=stats, classes=classes, today_sessions=today_sessions, last_sessions=last_sessions,
                           open_questions=open_questions, recent_exams=recent_exams)


# ---------- 반 ----------

@bp.route("/classes", methods=["GET", "POST"])
@staff_required
def classes():
    if request.method == "POST":
        try:
            name = _text("name", 60)
            desc = _text("description", 300, required=False)
        except ValueError as e:
            flash(str(e), "error")
        else:
            track = request.form.get("track") if request.form.get("track") in ("단과", "재종") else "재종"
            cid = execute("INSERT INTO classes (name, description, join_code, track) VALUES (?, ?, ?, ?)",
                          (name, desc, new_join_code(join_code_taken), track))
            audit("class_create", f"class:{cid}")
            flash(f"'{name}' 반을 만들었어요.", "ok")
            return redirect(url_for("teacher.class_detail", cid=cid))
    show_archived = request.args.get("archived") == "1"
    track = request.args.get("track") if request.args.get("track") in ("단과", "재종") else ""
    # 반끼리 비교: OMR로 올린 복습 테스트와 모의고사의 평균 점수를 종류별로 따로 (2026-11-30 운영자 지시: 득점률 대신 평균 점수)
    rate = """(SELECT {} FROM exam_results r JOIN students x ON x.id = r.student_id
                 JOIN mocks m ON m.id = r.mock_id JOIN books b ON b.id = m.book_id
                 WHERE x.class_id = c.id AND b.kind = '{}' AND b.is_practice = 0 AND m.full_score > 0)"""
    avg, full = "ROUND(AVG(r.score), 1)", "MAX(m.full_score)"
    right, items = "ROUND(AVG(r.score * m.n_items * 1.0 / m.full_score), 1)", "MAX(m.n_items)"
    rows = query(f"""SELECT c.*, COUNT(s.id) AS student_count, {rate.format(right, '복습 테스트')} AS exam_avg, {rate.format(items, '복습 테스트')} AS exam_full,
                           {rate.format(avg, '모의고사')} AS mock_avg, {rate.format(full, '모의고사')} AS mock_full
                    FROM classes c
                    LEFT JOIN students s ON s.class_id = c.id AND s.active = 1
                    WHERE c.archived = ? AND (? = '' OR c.track = ?) GROUP BY c.id ORDER BY c.is_test, c.track, c.name""",
                 (int(show_archived), track, track))
    counts = {r["track"]: r["n"] for r in query("""SELECT c.track, COUNT(s.id) AS n FROM classes c JOIN students s ON s.class_id = c.id
                                                    AND s.active = 1 WHERE c.archived = 0 AND c.is_test = 0 GROUP BY c.track""")}
    return render_template("teacher/classes.html", classes=rows, show_archived=show_archived, track=track, counts=counts)


@bp.route("/classes/<int:cid>")
@staff_required
def class_detail(cid):
    cls = _get_class(cid)
    tab = request.args.get("tab", "students")
    ctx = {"cls": cls, "tab": tab}
    if tab == "students":
        q = request.args.get("q", "").strip()
        page = _page()
        where, args = "s.class_id = ?", [cid]
        if q:
            where += " AND (s.name LIKE ? OR s.student_no LIKE ?)"
            args += [f"%{q}%", f"%{q}%"]
        total = query(f"SELECT COUNT(*) AS n FROM students s WHERE {where}", args, one=True)["n"]
        ctx["students"] = query(f"""
            SELECT s.id, s.name, s.student_no, s.target, s.active,
                   u.id AS account_id, u.last_login_at,
                   (SELECT ROUND(AVG(r.score * m.n_items * 1.0 / m.full_score), 1) FROM exam_results r JOIN mocks m ON m.id = r.mock_id
                      JOIN books b ON b.id = m.book_id WHERE r.student_id = s.id AND b.is_practice = 0 AND b.kind = '복습 테스트' AND m.full_score > 0) AS test_avg,
                   (SELECT ROUND(AVG(r.score), 1) FROM exam_results r JOIN mocks m ON m.id = r.mock_id
                      JOIN books b ON b.id = m.book_id WHERE r.student_id = s.id AND b.is_practice = 0 AND b.kind = '모의고사') AS mock_avg,
                   (SELECT COUNT(*) FROM questions WHERE student_id = s.id AND status = 'open') AS open_q
            FROM students s LEFT JOIN users u ON u.student_id = s.id
            WHERE {where} ORDER BY s.active DESC, s.name LIMIT ? OFFSET ?""",
            args + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
        ctx.update(q=q, page=page, pages=max(1, math.ceil(total / PAGE_SIZE)), total=total)
        ctx["codes"] = query("""SELECT c.*, s.name AS s_name, s.student_no AS s_no FROM student_codes c
                                LEFT JOIN students s ON s.id = c.student_id
                                WHERE c.class_id = ? ORDER BY c.student_id IS NOT NULL, c.id""", (cid,))
    elif tab == "notices":
        ctx["notices"] = query("""SELECT n.*, (SELECT COUNT(*) FROM notice_likes l WHERE l.notice_id = n.id) AS likes,
                                  (SELECT COUNT(*) FROM notice_reads r JOIN users u ON u.id = r.user_id
                                   JOIN students s ON s.id = u.student_id WHERE r.notice_id = n.id AND s.class_id = n.class_id) AS readers,
                                  (SELECT COUNT(*) FROM students s JOIN users u ON u.student_id = s.id
                                   WHERE s.class_id = n.class_id AND s.active = 1) AS members
                                  FROM notices n WHERE n.class_id = ? ORDER BY n.pinned DESC, n.created_at DESC""",
                               (cid,))
        ctx["tags"] = NOTICE_TAGS
        ctx["other_classes"] = query("""SELECT id, name, track FROM classes WHERE archived = 0 AND is_test = 0 AND id != ?
                                        ORDER BY track, name""", (cid,))
    elif tab == "videos":
        ctx["videos"] = query("SELECT * FROM videos WHERE class_id = ? ORDER BY created_at DESC", (cid,))
        ctx["today"] = date.today().isoformat()
    elif tab == "materials":
        ctx["materials"] = query("""SELECT m.*, f.original_name, f.size FROM materials m
                                    JOIN files f ON f.id = m.file_id
                                    WHERE m.class_id = ? ORDER BY m.created_at DESC""", (cid,))
    elif tab == "times":                              # 수업 시간: 요일·교시·시간·관·교실 (수업 일정의 수업 칸이 여기서 만들어진다)
        ctx["slots"] = query("SELECT * FROM timetable WHERE class_id = ? ORDER BY weekday, starts", (cid,))
        ctx["group"] = query("SELECT * FROM course_groups WHERE id = ?", (cls["group_id"],), one=True) if cls["group_id"] else None
        ctx["weekdays"] = "월화수목금토일"
    else:
        abort(404)
    return render_template("teacher/class_detail.html", **ctx)


@bp.route("/classes/<int:cid>/edit", methods=["POST"])
@staff_required
def class_edit(cid):
    _get_class(cid)
    try:
        name = _text("name", 60)
        desc = _text("description", 300, required=False)
    except ValueError as e:
        flash(str(e), "error")
    else:
        archived = 1 if request.form.get("archived") == "1" else 0
        track = request.form.get("track") if request.form.get("track") in ("단과", "재종") else None
        execute("UPDATE classes SET name = ?, description = ?, archived = ?, track = COALESCE(?, track) WHERE id = ?",
                (name, desc, archived, track, cid))
        audit("class_edit", f"class:{cid}")
        flash("반 정보를 저장했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=cid, tab="students"))


# ---------- 학생 ----------

def _student_fields():
    return {
        "name": _text("name", 40),
        "student_no": _text("student_no", 30),
        "target": _text("target", 60, required=False),
        "phone": _text("phone", 30, required=False),
        "parent_phone": _text("parent_phone", 30, required=False),
        "memo": _text("memo", 1000, required=False),
        "sms_ok": 0 if request.form.get("sms_off") == "1" else 1,
    }


@bp.route("/classes/<int:cid>/students", methods=["POST"])
@staff_required
def student_create(cid):
    _get_class(cid)
    try:
        f = _student_fields()
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("teacher.class_detail", cid=cid))
    if query("SELECT 1 FROM students WHERE student_no = ?", (f["student_no"],), one=True):
        flash("이미 등록된 아이디예요.", "error")
        return redirect(url_for("teacher.class_detail", cid=cid))
    sid = execute("""INSERT INTO students (class_id, name, student_no, target, phone_enc, memo_enc, parent_phone_enc, sms_ok)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                  (cid, f["name"], f["student_no"], f["target"], encrypt(f["phone"]), encrypt(f["memo"]),
                   encrypt(f["parent_phone"]), f["sms_ok"]))
    audit("student_create", f"student:{sid}")
    flash(f"{f['name']} 학생을 등록했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=cid))


@bp.route("/classes/<int:cid>/import", methods=["POST"])
@staff_required
def student_import(cid):
    """CSV 일괄 등록. 헤더: 이름,아이디(또는 수험번호),연락처,학부모연락처,목표,메모 (연락처 이후는 선택)"""
    _get_class(cid)
    upload = request.files.get("csv")
    if not upload or not upload.filename.lower().endswith(".csv"):
        flash("CSV 파일을 선택해 주세요.", "error")
        return redirect(url_for("teacher.class_detail", cid=cid))
    raw = upload.read(5 * 1024 * 1024 + 1)
    if len(raw) > 5 * 1024 * 1024:
        flash("CSV 파일은 5MB까지 등록할 수 있어요.", "error")
        return redirect(url_for("teacher.class_detail", cid=cid))
    for enc in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        flash("파일을 읽을 수 없어요. 엑셀에서 'CSV UTF-8'로 다시 저장해 주세요.", "error")
        return redirect(url_for("teacher.class_detail", cid=cid))

    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames or "이름" not in reader.fieldnames or not ({"아이디", "수험번호"} & set(reader.fieldnames)):
        flash("첫 줄에 '이름,아이디' 열 제목이 있어야 해요.", "error")
        return redirect(url_for("teacher.class_detail", cid=cid))

    db = get_db()
    existing = {r["student_no"] for r in query("SELECT student_no FROM students")}
    added, skipped = 0, []
    for line_no, row in enumerate(reader, start=2):
        name = (row.get("이름") or "").strip()
        no = (row.get("아이디") or row.get("수험번호") or "").strip()
        if not name or not no or len(name) > 40 or len(no) > 30:
            skipped.append(f"{line_no}행(형식 오류)")
            continue
        if no in existing:
            skipped.append(f"{line_no}행({no} 중복)")
            continue
        db.execute("""INSERT INTO students (class_id, name, student_no, target, phone_enc, memo_enc, parent_phone_enc)
                      VALUES (?, ?, ?, ?, ?, ?, ?)""",
                   (cid, name, no, (row.get("목표") or "").strip()[:60],
                    encrypt((row.get("연락처") or row.get("학생연락처") or "").strip()[:30]),
                    encrypt((row.get("메모") or "").strip()[:1000]),
                    encrypt((row.get("학부모연락처") or "").strip()[:30])))
        existing.add(no)
        added += 1
        if added > 3000:
            break
    db.commit()
    audit("student_import", f"class:{cid} added:{added}")
    flash(f"{added}명을 등록했어요." + (f" 건너뜀: {', '.join(skipped[:10])}" +
          (f" 외 {len(skipped) - 10}건" if len(skipped) > 10 else "") if skipped else ""),
          "ok" if added else "error")
    return redirect(url_for("teacher.class_detail", cid=cid))


@bp.route("/students")
@staff_required
def students():
    q = request.args.get("q", "").strip()
    track = request.args.get("track") if request.args.get("track") in ("단과", "재종") else ""
    page = _page()
    where, args = "1 = 1", []
    if q:
        where = "(s.name LIKE ? OR s.student_no LIKE ?)"
        args = [f"%{q}%", f"%{q}%"]
    if track:
        where += " AND c.track = ?"
        args.append(track)
    cls = request.args.get("cls", type=int)
    if cls:
        where += " AND c.id = ?"
        args.append(cls)
    if not q and not cls:                                      # 연습반(실장 TEST반)은 이름·아이디로 찾거나 반을 고를 때만
        where += " AND c.is_test = 0"
    total = query(f"SELECT COUNT(*) AS n FROM students s JOIN classes c ON c.id = s.class_id WHERE {where}", args, one=True)["n"]
    rows = query(f"""SELECT s.id, s.name, s.student_no, s.target, s.active, c.name AS class_name, c.track
                     FROM students s JOIN classes c ON c.id = s.class_id
                     WHERE {where} ORDER BY s.name LIMIT ? OFFSET ?""",
                 args + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
    classes = query("SELECT id, name FROM classes WHERE archived = 0" + (" AND track = ?" if track else "") + " ORDER BY name", [track] if track else [])
    return render_template("teacher/students.html", students=rows, q=q, page=page, track=track, cls=cls, classes=classes,
                           pages=max(1, math.ceil(total / PAGE_SIZE)), total=total)


@bp.route("/students/<int:sid>")
@staff_required
def student_detail(sid):
    s = _get_student(sid)
    audit("student_view", f"student:{sid}")
    notes = [dict(n, body=decrypt(n["body_enc"]))
             for n in query("SELECT * FROM notes WHERE student_id = ? ORDER BY created_at DESC", (sid,))]
    questions = query("SELECT * FROM questions WHERE student_id = ? ORDER BY created_at DESC LIMIT 20", (sid,))
    account = query("SELECT id, username, nickname, last_login_at, must_change_pw, locked_until FROM users WHERE student_id = ?",
                    (sid,), one=True)
    all_classes = query("SELECT id, name FROM classes WHERE archived = 0 ORDER BY name")
    engagement = None
    if account:
        engagement = {"streak": streak_info(account["id"])}
    plink = (request.url_root.rstrip("/") + url_for("care.parent_page", token=s["parent_token"])) if s["parent_token"] else ""
    from views.care import parent_report
    rep = parent_report(sid, limit=200)          # 학부모 리포트와 같은 복테·모의고사·단원·코멘트 (시즌 전체)
    import analysis
    from views.care import kind_view, num_fmt
    kind = analysis.kind_arg(request.args.get("kind"), rep["last"]["kind"] if rep["last"] else "복습 테스트")   # 탭: 복습 테스트 / 모의고사
    kv = kind_view(rep["exams"], kind, n=200)
    kind_counts = {k: sum(1 for e in rep["exams"] if e["kind"] == k) for k in analysis.KIND_KEYS.values()}
    return render_template("teacher/student_detail.html", rep=rep, s=s, phone=decrypt(s["phone_enc"]), parent_phone=decrypt(s["parent_phone_enc"]), plink=plink,
                           memo=decrypt(s["memo_enc"]), k=kv, chart=kv["chart"], kind=kind, kind_counts=kind_counts, fmt=num_fmt, notes=notes,
                           questions=questions, account=account, all_classes=all_classes,
                           note_categories=NOTE_CATEGORIES, engagement=engagement,
                           diag=__import__("diag").load(account["id"]) if account else None, basic=__import__("basic").load(account["id"]) if account else None)


@bp.route("/students/<int:sid>/edit", methods=["POST"])
@staff_required
def student_edit(sid):
    old = _get_student(sid)
    try:
        f = _student_fields()
        class_id = int(request.form.get("class_id", ""))
    except ValueError as e:
        flash(str(e) if str(e) else "입력값을 확인해 주세요.", "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    _get_class(class_id)
    dup = query("SELECT 1 FROM students WHERE student_no = ? AND id != ?", (f["student_no"], sid), one=True)
    dup = dup or query("SELECT 1 FROM users WHERE username = ? AND (student_id IS NULL OR student_id != ?)",
                       (f["student_no"], sid), one=True)
    if dup:
        flash("이미 등록된 아이디예요.", "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    active = 1 if request.form.get("active") == "1" else 0
    execute("""UPDATE students SET class_id = ?, name = ?, student_no = ?, target = ?,
               phone_enc = ?, memo_enc = ?, active = ?, parent_phone_enc = ?, sms_ok = ? WHERE id = ?""",
            (class_id, f["name"], f["student_no"], f["target"], reencrypt(f["phone"], old["phone_enc"]),
             reencrypt(f["memo"], old["memo_enc"]), active, reencrypt(f["parent_phone"], old["parent_phone_enc"]),
             f["sms_ok"], sid))
    if not active:
        # 비활성(퇴원) 학생은 로그인 차단
        execute("DELETE FROM users WHERE student_id = ?", (sid,))
    else:
        # 학생 아이디는 수험번호와 같게 유지
        execute("UPDATE users SET username = ? WHERE student_id = ?", (f["student_no"], sid))
    audit("student_edit", f"student:{sid}")
    flash("학생 정보를 저장했어요.", "ok")
    return redirect(url_for("teacher.student_detail", sid=sid))


@bp.route("/students/<int:sid>/delete", methods=["POST"])
@teacher_required
def student_delete(sid):
    s = _get_student(sid)
    if request.form.get("confirm_name", "").strip() != s["name"]:
        flash("삭제하려면 학생 이름을 정확히 입력해 주세요.", "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    # 개인정보 파기: 질문·추가 질문 첨부 사진까지 지운다. 기록을 지운 뒤 파일을 지워야 중간에 실패해도 기록이 깨지지 않는다
    file_ids = [r["image_id"] for r in query("""
        SELECT image_id FROM questions WHERE student_id = ? AND image_id IS NOT NULL
        UNION
        SELECT f.image_id FROM followups f JOIN questions q ON q.id = f.question_id
        WHERE q.student_id = ? AND f.image_id IS NOT NULL
        UNION ALL
        SELECT i.file_id FROM question_images i JOIN questions q ON q.id = i.question_id WHERE q.student_id = ?""", (sid, sid, sid))]
    execute("DELETE FROM students WHERE id = ?", (sid,))
    for file_id in file_ids:
        delete_file(file_id)
    audit("student_delete", f"student:{sid} no:{s['student_no']}")
    flash(f"{s['name']} 학생과 관련 기록을 모두 삭제했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=s["class_id"]))


@bp.route("/students/<int:sid>/notes", methods=["POST"])
@staff_required
def note_create(sid):
    _get_student(sid)
    try:
        body = _text("body", 3000)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    category = request.form.get("category", "학습")
    if category not in NOTE_CATEGORIES:
        category = "기타"
    execute("INSERT INTO notes (student_id, category, body_enc) VALUES (?, ?, ?)",
            (sid, category, encrypt(body)))
    audit("note_create", f"student:{sid}")
    return redirect(url_for("teacher.student_detail", sid=sid) + "#notes")


@bp.route("/notes/<int:nid>/delete", methods=["POST"])
@staff_required
def note_delete(nid):
    note = query("SELECT * FROM notes WHERE id = ?", (nid,), one=True)
    if note is None:
        abort(404)
    execute("DELETE FROM notes WHERE id = ?", (nid,))
    audit("note_delete", f"student:{note['student_id']} note:{nid}")
    return redirect(url_for("teacher.student_detail", sid=note["student_id"]) + "#notes")


# ---------- 학생 계정 ----------

def _issue_account(student):
    temp = generate_temp_password()
    existing = query("SELECT id FROM users WHERE student_id = ?", (student["id"],), one=True)
    if existing:
        execute("""UPDATE users SET password_hash = ?, must_change_pw = 1, failed_attempts = 0,
                   locked_until = NULL, username = ?, session_version = session_version + 1 WHERE id = ?""",
                (hash_password(temp), student["student_no"], existing["id"]))
    else:
        if query("SELECT 1 FROM users WHERE username = ?", (student["student_no"],), one=True):
            raise ValueError(f"아이디 {student['student_no']} 가 이미 사용 중이에요.")
        # 닉네임은 가입 시 자동으로 정해진다 (Q&A 게시판에서 실명 대신 표시)
        execute("""INSERT INTO users (role, username, nickname, password_hash, student_id, must_change_pw, need_diag)
                   VALUES ('student', ?, ?, ?, ?, 1, 2)""",
                (student["student_no"], generate_nickname(nickname_taken), hash_password(temp), student["id"]))
    return temp


@bp.route("/students/<int:sid>/account", methods=["POST"])
@staff_required
def student_account(sid):
    s = _get_student(sid)
    if not s["active"]:
        flash("퇴원한 학생은 계정을 발급할 수 없어요.", "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    try:
        temp = _issue_account(s)
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("teacher.student_detail", sid=sid))
    audit("account_issue", f"student:{sid}")
    # 임시 비밀번호는 저장하지 않고 이 응답에서 한 번만 보여준다
    return render_template("teacher/temp_password.html", s=s, username=s["student_no"], temp=temp)


@bp.route("/students/<int:sid>/account/delete", methods=["POST"])
@staff_required
def student_account_delete(sid):
    _get_student(sid)
    execute("DELETE FROM users WHERE student_id = ?", (sid,))
    audit("account_delete", f"student:{sid}")
    flash("학생 계정을 삭제했어요. 학습 기록은 그대로 남아요.", "ok")
    return redirect(url_for("teacher.student_detail", sid=sid))


@bp.route("/classes/<int:cid>/accounts", methods=["POST"])
@staff_required
def class_accounts(cid):
    """계정이 없는 학생들에게 일괄 발급하고 임시 비밀번호 CSV 를 한 번만 내려준다."""
    cls = _get_class(cid)
    targets = query("""SELECT s.* FROM students s LEFT JOIN users u ON u.student_id = s.id
                       WHERE s.class_id = ? AND s.active = 1 AND u.id IS NULL ORDER BY s.name""", (cid,))
    if not targets:
        flash("모든 학생에게 이미 계정이 있어요.", "ok")
        return redirect(url_for("teacher.class_detail", cid=cid))
    rows = []
    for s in targets:
        try:
            rows.append((s["name"], s["student_no"], _issue_account(s)))
        except ValueError:
            rows.append((s["name"], s["student_no"], "(발급 실패: 아이디 중복)"))
    audit("account_bulk_issue", f"class:{cid} count:{len(rows)}")
    return _csv_response(f"accounts_class{cls['id']}.csv", ["이름", "아이디", "임시비밀번호"], rows)


# ---------- 질문답변 ----------

@bp.route("/consults", endpoint="consults")
@bp.route("/inquiries", endpoint="inquiries")
@bp.route("/questions")
@staff_required
def questions():
    """질문(/questions, 학습질문만), 학습상담(/consults), 행정문의(/inquiries). 같은 목록 틀을 쓴다."""
    kind = {"teacher.consults": "학습상담", "teacher.inquiries": "행정문의"}.get(request.endpoint, "")
    cons = bool(kind)
    types = [kind or "학습질문"]
    if not cons and (request.args.get("qtype") == "학습상담" or request.args.get("mine") == "1"):      # 옛 주소
        return redirect(url_for("teacher.consults", status=request.args.get("status"), mine=request.args.get("mine")))
    if not cons and request.args.get("qtype") == "행정문의":
        return redirect(url_for("teacher.inquiries", status=request.args.get("status")))
    status = request.args.get("status", "all" if request.args.get("q") or request.args.get("mine") == "1" else "open")   # 검색은 기본으로 모든 상태에서
    if status not in ("open", "answered", "all"):
        status = "open"
    page = _page()
    where, args = ("1 = 1", []) if status == "all" else ("q.status = ?", [status])
    where += f" AND q.qtype = '{types[0]}'"
    qtype = request.args.get("qtype", "")
    if qtype in types:
        where += " AND q.qtype = ?"
        args = args + [qtype]
    unit = request.args.get("unit", "")
    if unit in UNITS:
        where += " AND q.unit = ?"
        args = args + [unit]
    else:
        unit = ""
    word = request.args.get("q", "").strip()[:60]               # 제목 검색 ([교재-페이지-번호] 로 같은 문항 모아 보기)
    if word:
        where += " AND (q.title LIKE ? OR q.body LIKE ?)"
        args = args + [f"%{word}%", f"%{word}%"]
    faq = request.args.get("faq") == "1"
    if faq:
        where += " AND q.faq = 1"
    reported = request.args.get("reported") == "1"             # 신고가 들어와 확인을 기다리는 글
    if reported:
        where += " AND EXISTS (SELECT 1 FROM question_reports r WHERE r.question_id = q.id AND r.state = 'open')"
    if request.args.get("mine") == "1":                        # 나를 지정한 학습상담
        where += " AND q.assignee_id = ?"
        args = args + [g.user["id"]]
    if g.user["role"] == "assistant":                          # 다른 조교를 지정한 학습상담은 보이지 않는다
        where += " AND NOT (q.qtype = '학습상담' AND q.assignee_id IS NOT NULL AND q.assignee_id != ?)"
        args = args + [g.user["id"]]
    total = query(f"SELECT COUNT(*) AS n FROM questions q WHERE {where}", args, one=True)["n"]
    rows = query(f"""SELECT q.*, s.name, s.student_no, c.name AS class_name, u.nickname,
                            (SELECT COALESCE(NULLIF(x.display_name, ''), x.username) FROM users x WHERE x.id = q.assignee_id) AS assignee_name,
                            (SELECT COUNT(*) FROM followups WHERE question_id = q.id) AS followup_count,
                            (SELECT COUNT(*) FROM question_reports r WHERE r.question_id = q.id AND r.state = 'open') AS n_reports
                     FROM questions q
                     JOIN students s ON s.id = q.student_id JOIN classes c ON c.id = s.class_id
                     LEFT JOIN users u ON u.student_id = s.id
                     WHERE {where} ORDER BY q.created_at {'ASC' if status == 'open' else 'DESC'}
                     LIMIT ? OFFSET ?""", args + [PAGE_SIZE, (page - 1) * PAGE_SIZE])
    me = query("SELECT ta_intro FROM users WHERE id = ?", (g.user["id"],), one=True)
    return render_template("teacher/questions.html", word=word, faq=faq, questions=rows, status=status, page=page, mine=request.args.get("mine") == "1",
                           qtype=qtype, qtypes=types, cons=cons, kind=kind, unit=unit, units=UNITS, pages=max(1, math.ceil(total / PAGE_SIZE)), my_intro=me["ta_intro"])


@bp.route("/me/intro", methods=["POST"])
@staff_required
def my_intro():
    """조교 소개 한 줄: 학생이 학습상담 조교를 고를 때 보인다."""
    execute("UPDATE users SET ta_intro = ? WHERE id = ?", (request.form.get("intro", "").strip()[:80], g.user["id"]))
    flash("소개를 저장했어요.", "ok")
    return redirect(url_for("auth.change_password"))


@bp.route("/questions/<int:qid>", methods=["GET", "POST"])
@staff_required
def question_detail(qid):
    return _question_detail(qid)


def _only_greeting(body):
    """조교 답변 칸에 미리 들어 있는 인사말(templates/teacher/question_detail.html)에서 한 글자도 더 쓰지 않았는지."""
    lines = [x.strip() for x in body.splitlines() if x.strip()]
    fixed = {"질문 남겨주셔서 고마워요.", "혹여나 더 궁금하신 게 있으시다면 편하게 질문 남겨주세요!", "고마워요 :)"}
    return bool(lines) and all(x in fixed or (x.startswith("안녕하세요 :)") and x.endswith("조교예요.")) for x in lines)


def _question_detail(qid):
    q = query("""SELECT q.*, s.name, s.student_no, s.id AS sid, c.name AS class_name, u.nickname,
                        (SELECT COALESCE(NULLIF(x.display_name, ''), x.username) FROM users x WHERE x.id = q.assignee_id) AS assignee_name
                 FROM questions q
                 JOIN students s ON s.id = q.student_id JOIN classes c ON c.id = s.class_id
                 LEFT JOIN users u ON u.student_id = s.id
                 WHERE q.id = ?""", (qid,), one=True)
    if q is None:
        abort(404)
    import consult
    if not consult.can_answer(q, g.user):                      # 다른 조교를 지정한 학습상담
        abort(403)
    if request.method == "POST":
        try:
            body = _text("body", 5000)
            if _only_greeting(body):                              # 미리 넣어 둔 인사말만 있는 답
                raise ValueError("답변 내용을 입력해 주세요. 인사말만 있어요.")
        except ValueError as e:
            flash(str(e), "error")
        else:
            execute("INSERT INTO answers (question_id, author_id, body) VALUES (?, ?, ?)",
                    (qid, g.user["id"], body))
            execute("UPDATE questions SET status = 'answered' WHERE id = ?", (qid,))
            audit("question_answer", f"question:{qid}")
            flash("답변을 등록했어요.", "ok")
            from views.pwa import notify_student
            notify_student(q["sid"], "질문에 답변이 달렸어요", q["title"], url_for("student.question_detail", qid=qid))
            return redirect(url_for("teacher.question_detail", qid=qid))   # 등록은 등록만. 이전, 다음, 닫기는 따로 누른다
    reports = query("""SELECT r.reason, r.state, r.created_at, s.name FROM question_reports r JOIN students s ON s.id = r.student_id
                       WHERE r.question_id = ? ORDER BY r.created_at""", (qid,))
    prev_id, next_id = queue_around(_open_ids(), qid)
    g.q_kind = q["qtype"]                                   # 메뉴와 탭 표시
    return render_template("teacher/question_detail.html", q=q, thread=question_thread(qid), prev_id=prev_id, next_id=next_id, reports=reports)


@bp.route("/questions/<int:qid>/moderate", methods=["POST"])
@staff_required
def question_moderate(qid):
    """신고된 글 처리: hide(다른 학생에게 숨김), dismiss(문제 없음), show(숨김 해제)."""
    query("SELECT 1 FROM questions WHERE id = ?", (qid,), one=True) or abort(404)
    act = request.form.get("action")
    if act == "hide":
        execute("UPDATE questions SET hidden = 1, faq = 0 WHERE id = ?", (qid,))
        execute("UPDATE question_reports SET state = 'hidden' WHERE question_id = ? AND state = 'open'", (qid,))
        flash("글을 숨겼어요. 쓴 학생과 선생님, 조교에게만 보여요.", "ok")
    elif act == "dismiss":
        execute("UPDATE question_reports SET state = 'dismissed' WHERE question_id = ? AND state = 'open'", (qid,))
        flash("신고를 문제 없음으로 닫았어요.", "ok")
    elif act == "show":
        execute("UPDATE questions SET hidden = 0 WHERE id = ?", (qid,))
        flash("숨김을 풀었어요.", "ok")
    else:
        abort(400)
    audit("question_moderate", f"question:{qid} {act}")
    return redirect(url_for("teacher.question_detail", qid=qid))


def queue_around(ids, cur):
    """대기 줄(ids, 오래된 것부터)에서 지금 글의 이전과 다음. 지금 글이 줄에 없으면(이미 끝난 글) 다음은 줄의 첫 글."""
    if cur in ids:
        i = ids.index(cur)
        return (ids[i - 1] if i > 0 else None), (ids[i + 1] if i + 1 < len(ids) else None)
    return None, (ids[0] if ids else None)


def _open_ids():
    """답할 대기 질문의 줄 (다른 조교를 지정한 학습상담은 건너뛴다)."""
    return [r["id"] for r in query("""SELECT id FROM questions WHERE status = 'open' AND NOT (? = 'assistant' AND qtype = '학습상담'
                    AND assignee_id IS NOT NULL AND assignee_id != ?) ORDER BY created_at, id""", (g.user["role"], g.user["id"]))]


def _answer_mine_or_404(aid):
    """수정하거나 삭제할 답변. 강사는 모든 답변, 조교는 자기가 쓴 답변만 (2026-11-30 운영자 결정: 조교도 수정과 삭제)."""
    a = query("SELECT * FROM answers WHERE id = ?", (aid,), one=True)
    if a is None:
        abort(404)
    if g.user["role"] != "teacher" and a["author_id"] != g.user["id"]:
        abort(403)
    return a


@bp.route("/answers/<int:aid>/edit", methods=["POST"])
@staff_required
def answer_edit(aid):
    a = _answer_mine_or_404(aid)
    try:
        body = _text("body", 5000)
    except ValueError as e:
        flash(str(e), "error")
    else:
        execute("UPDATE answers SET body = ? WHERE id = ?", (body, aid))
        audit("answer_edit", f"answer:{aid}")
        flash("답변을 수정했어요.", "ok")
    return redirect(url_for("teacher.question_detail", qid=a["question_id"]))


@bp.route("/answers/<int:aid>/delete", methods=["POST"])
@staff_required
def answer_delete(aid):
    a = _answer_mine_or_404(aid)
    execute("DELETE FROM answers WHERE id = ?", (aid,))
    if not query("SELECT 1 FROM answers WHERE question_id = ?", (a["question_id"],), one=True):   # 답변이 하나도 안 남으면 다시 대기
        execute("UPDATE questions SET status = 'open' WHERE id = ?", (a["question_id"],))
    audit("answer_delete", f"answer:{aid}")
    flash("답변을 삭제했어요.", "ok")
    return redirect(url_for("teacher.question_detail", qid=a["question_id"]))


@bp.route("/questions/<int:qid>/reopen", methods=["POST"])
@staff_required
def question_reopen(qid):
    execute("UPDATE questions SET status = 'open' WHERE id = ?", (qid,))
    return redirect(url_for("teacher.question_detail", qid=qid))


# ---------- 공지 / 자료 ----------

@bp.route("/classes/<int:cid>/notices", methods=["POST"])
@staff_required
def notice_create(cid):
    _get_class(cid)
    try:
        title = _text("title", 120)
        body = _text("body", 5000)
        textbook = _text("textbook", 60, required=False)
    except ValueError as e:
        flash(str(e), "error")
    else:
        tag = request.form.get("tag", "공지")
        if tag not in NOTICE_TAGS:
            tag = "공지"
        # 같은 공지를 다른 반에도 (휴강·정오처럼 여러 반 공통인 글)
        also = {int(x) for x in request.form.getlist("also") if x.isdigit()} - {cid}
        targets = [cid] + [r["id"] for r in query(
            f"SELECT id FROM classes WHERE archived = 0 AND id IN ({','.join('?' * len(also))})", tuple(also))] if also else [cid]
        from views.pwa import notify_class
        for target in targets:
            nid = execute("INSERT INTO notices (class_id, tag, textbook, title, body, pinned) VALUES (?, ?, ?, ?, ?, ?)",
                          (target, tag, textbook, title, body, 1 if request.form.get("pinned") else 0))
            audit("notice_create", f"notice:{nid}")
            notify_class(target, f"새 {tag}", title, url_for("student.notice_detail", nid=nid))
        flash("공지를 등록했어요." if len(targets) == 1 else f"공지를 {len(targets)}개 반에 등록했어요.", "ok")
        return redirect(url_for("teacher.class_detail", cid=cid, tab="notices") + "#notice-list")
    return redirect(url_for("teacher.class_detail", cid=cid, tab="notices"))


@bp.route("/notices/<int:nid>/pin", methods=["POST"])
@staff_required
def notice_pin(nid):
    n = query("SELECT * FROM notices WHERE id = ?", (nid,), one=True)
    if n is None:
        abort(404)
    execute("UPDATE notices SET pinned = ? WHERE id = ?", (0 if n["pinned"] else 1, nid))
    return redirect(url_for("teacher.class_detail", cid=n["class_id"], tab="notices"))


@bp.route("/notices/<int:nid>/edit", methods=["POST"])
@staff_required
def notice_edit(nid):
    """오타 고치기: 지우고 다시 쓰지 않아도 되게. 다시 알림은 보내지 않는다."""
    n = query("SELECT * FROM notices WHERE id = ?", (nid,), one=True)
    if n is None:
        abort(404)
    try:
        title, body = _text("title", 120), _text("body", 5000)
        textbook = _text("textbook", 60, required=False)
    except ValueError as e:
        flash(str(e), "error")
    else:
        tag = request.form.get("tag") if request.form.get("tag") in NOTICE_TAGS else n["tag"]
        ids = [nid]
        if request.form.get("siblings") == "1":                # '다른 반에도 등록'로 같이 올린 공지 (같은 글·1분 안)
            ids += [r["id"] for r in query("""SELECT id FROM notices WHERE id != ? AND title = ? AND body = ? AND tag = ?
                                              AND ABS(strftime('%s', created_at) - strftime('%s', ?)) <= 60""",
                                           (nid, n["title"], n["body"], n["tag"], n["created_at"]))]
        for i in ids:
            execute("UPDATE notices SET tag = ?, textbook = ?, title = ?, body = ? WHERE id = ?", (tag, textbook, title, body, i))
            audit("notice_edit", f"notice:{i}")
        flash("공지를 수정했어요." if len(ids) == 1 else f"공지를 {len(ids)}개 반에서 수정했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=n["class_id"], tab="notices"))


@bp.route("/notices/<int:nid>/delete", methods=["POST"])
@staff_required
def notice_delete(nid):
    n = query("SELECT * FROM notices WHERE id = ?", (nid,), one=True)
    if n is None:
        abort(404)
    execute("DELETE FROM notices WHERE id = ?", (nid,))
    audit("notice_delete", f"notice:{nid}")
    return redirect(url_for("teacher.class_detail", cid=n["class_id"], tab="notices"))


@bp.route("/classes/<int:cid>/materials", methods=["POST"])
@staff_required
def material_create(cid):
    _get_class(cid)
    try:
        title = _text("title", 120)
        file_id = save_upload(request.files.get("file"), MATERIAL_EXTS)
    except ValueError as e:
        flash(str(e), "error")
    else:
        mid = execute("INSERT INTO materials (class_id, title, file_id) VALUES (?, ?, ?)", (cid, title, file_id))
        audit("material_upload", f"material:{mid}")
        flash("자료를 등록했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=cid, tab="materials"))


@bp.route("/materials/<int:mid>/delete", methods=["POST"])
@staff_required
def material_delete(mid):
    m = query("SELECT * FROM materials WHERE id = ?", (mid,), one=True)
    if m is None:
        abort(404)
    execute("DELETE FROM materials WHERE id = ?", (mid,))
    delete_file(m["file_id"])
    audit("material_delete", f"material:{mid}")
    return redirect(url_for("teacher.class_detail", cid=m["class_id"], tab="materials"))


# ---------- 강의 영상 (외부 링크 + 만료일) ----------

@bp.route("/classes/<int:cid>/videos", methods=["POST"])
@staff_required
def video_create(cid):
    _get_class(cid)
    try:
        title = _text("title", 120)
        url = validate_https_url(request.form.get("url"), VIDEO_HOSTS)
        duration = _text("duration", 10, required=False)
        expires = request.form.get("expires_on", "").strip()
        expires = date.fromisoformat(expires).isoformat() if expires else None
    except ValueError as e:
        msg = str(e)
        flash(msg if any(k in msg for k in ("입력", "주소", "링크")) else "만료일 형식을 확인해 주세요.", "error")
        session["video_draft"] = {k: request.form.get(k, "")[:500] for k in ("title", "url", "duration", "expires_on")}
    else:
        vid = execute("INSERT INTO videos (class_id, title, url, duration, expires_on) VALUES (?, ?, ?, ?, ?)",
                      (cid, title, url, duration, expires))
        audit("video_create", f"video:{vid}")
        flash("강의 영상을 등록했어요.", "ok")
    return redirect(url_for("teacher.class_detail", cid=cid, tab="videos"))


@bp.route("/videos/<int:vid>/delete", methods=["POST"])
@staff_required
def video_delete(vid):
    v = query("SELECT * FROM videos WHERE id = ?", (vid,), one=True)
    if v is None:
        abort(404)
    execute("DELETE FROM videos WHERE id = ?", (vid,))
    audit("video_delete", f"video:{vid}")
    return redirect(url_for("teacher.class_detail", cid=v["class_id"], tab="videos"))


# ---------- 조교 계정 ----------

_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{3,30}$")


def _get_assistant(uid):
    row = query("SELECT * FROM users WHERE id = ? AND role = 'assistant'", (uid,), one=True)
    if row is None:
        abort(404)
    return row


def answer_counts(month):
    """조교 월별 질문 답변 수 (월급 산정용). month 'YYYY-MM'.
    질문마다 가장 먼저 달린 답변 = Main 답변, 그 질문의 나머지 답변(재질문에 대한 답 등) = 부가 답변.
    학습상담은 건당으로 따로 센다(consult.consult_counts).
    답변이 달린 날짜의 달로 센다. {author_id: {"main": n, "extra": n}}"""
    out = {}
    for r in query("""SELECT a.author_id AS u,
                             SUM(a.id = (SELECT MIN(x.id) FROM answers x WHERE x.question_id = a.question_id)) AS main,
                             SUM(a.id != (SELECT MIN(x.id) FROM answers x WHERE x.question_id = a.question_id)) AS extra
                      FROM answers a JOIN questions q ON q.id = a.question_id
                      WHERE strftime('%Y-%m', a.created_at) = ? AND q.qtype != '학습상담' GROUP BY a.author_id""", (month,)):
        out[r["u"]] = {"main": r["main"] or 0, "extra": r["extra"] or 0}
    return out


def _month_arg():
    m = request.args.get("month", "")
    return m if re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m) else date.today().strftime("%Y-%m")


@bp.route("/staff/answers.csv")
@teacher_required
def staff_answers_csv():
    """조교 월별 답변 수 내려받기 (엑셀에서 열림)."""
    month = _month_arg()
    counts = answer_counts(month)
    out = io.StringIO()
    w = csv.writer(out)
    import consult
    cons = consult.consult_counts(month)
    from views.care import paper_review_counts
    hw = paper_review_counts(month)
    w.writerow(["월", "조교", "아이디", "첫 답변", "추가 답변", "질문 답변 합계", "학습상담(건)", "복습 테스트 첨삭(건)"])
    for a in query("SELECT * FROM users WHERE role = 'assistant' ORDER BY display_name"):
        c = counts.get(a["id"], {"main": 0, "extra": 0})
        w.writerow(map(_csv_cell, [month, a["display_name"], a["username"], c["main"], c["extra"], c["main"] + c["extra"], cons.get(a["id"], 0), hw.get(a["id"], 0)]))
    audit("staff_answers_csv", month)
    return Response("\ufeff" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=answers-{month}.csv"})


@bp.route("/staff", methods=["GET", "POST"])
@teacher_required
def staff():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        try:
            display_name = _text("display_name", 20)
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("teacher.staff"))
        if not _USERNAME.match(username):
            flash("아이디는 영문, 숫자, _ . - 로 3~30자예요. (예: ta_kim)", "error")
        elif query("SELECT 1 FROM users WHERE username = ?", (username,), one=True) or                 query("SELECT 1 FROM students WHERE student_no = ?", (username,), one=True):
            flash("이미 있는 아이디예요. 학생 아이디와도 겹치면 안 돼요.", "error")
        else:
            temp = generate_temp_password()
            uid = execute("""INSERT INTO users (role, username, display_name, password_hash, must_change_pw)
                             VALUES ('assistant', ?, ?, ?, 1)""", (username, display_name, hash_password(temp)))
            audit("assistant_create", f"user:{uid}")
            return render_template("teacher/staff_password.html", username=username, display_name=display_name,
                                   temp=temp)
    month = _month_arg()
    counts = answer_counts(month)
    import consult
    cons = consult.consult_counts(month)
    from views.care import paper_review_counts
    hw = paper_review_counts(month)
    rows = [dict(r, main=counts.get(r["id"], {}).get("main", 0), extra=counts.get(r["id"], {}).get("extra", 0), consult=cons.get(r["id"], 0),
                 hw=hw.get(r["id"], 0))
            for r in query("""SELECT u.*, (SELECT COUNT(*) FROM answers WHERE author_id = u.id) AS answer_count
                              FROM users u WHERE role = 'assistant' ORDER BY disabled, display_name""")]
    return render_template("teacher/staff.html", staff=rows, month=month)


@bp.route("/staff/<int:uid>/reset", methods=["POST"])
@teacher_required
def staff_reset(uid):
    a = _get_assistant(uid)
    temp = generate_temp_password()
    execute("""UPDATE users SET password_hash = ?, must_change_pw = 1, failed_attempts = 0, locked_until = NULL,
               session_version = session_version + 1 WHERE id = ?""", (hash_password(temp), uid))
    audit("assistant_reset", f"user:{uid}")
    return render_template("teacher/staff_password.html", username=a["username"], display_name=a["display_name"],
                           temp=temp)


@bp.route("/staff/<int:uid>/toggle", methods=["POST"])
@teacher_required
def staff_toggle(uid):
    a = _get_assistant(uid)
    disabled = 0 if a["disabled"] else 1
    execute("UPDATE users SET disabled = ? WHERE id = ?", (disabled, uid))
    audit("assistant_disable" if disabled else "assistant_enable", f"user:{uid}")
    flash(f"{a['display_name']} 조교 계정을 {'사용 중지' if disabled else '사용 재개'}했어요.", "ok")
    return redirect(url_for("teacher.staff"))


# ---------- 학생 회원가입 승인 ----------

@bp.app_context_processor
def _pending_signups():
    user = g.get("user")
    if user is None or user["role"] not in ("teacher", "assistant"):
        return {}
    hide = ("AND NOT (qtype = '학습상담' AND assignee_id IS NOT NULL AND assignee_id != ?)", (user["id"],))         if user["role"] == "assistant" else ("", ())
    return {"pending_signups": query("SELECT COUNT(*) AS n FROM signup_requests", one=True)["n"],
            "question_wait": query("SELECT COUNT(*) AS n FROM questions WHERE status = 'open' AND qtype = '학습질문'", one=True)["n"],
            "inquiry_wait": query("SELECT COUNT(*) AS n FROM questions WHERE status = 'open' AND qtype = '행정문의'", one=True)["n"],
            "consult_wait": query(f"SELECT COUNT(*) AS n FROM questions WHERE status = 'open' AND qtype = '학습상담' {hide[0]}", hide[1], one=True)["n"]}


@bp.route("/classes/<int:cid>/codes", methods=["POST"])
@staff_required
def class_codes(cid):
    """학생 개별 가입 코드: 붙여넣어 등록(행정 시스템에서 뽑은 것) / 사이트에서 난수로 만들기 / 안 쓴 코드 지우기."""
    _get_class(cid)
    action = request.form.get("action")
    back = redirect(url_for("teacher.class_detail", cid=cid) + "#codes")
    if action == "paste":
        added, dup, bad = 0, [], []
        for line in request.form.get("codes", "").splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.replace("\t", ",").split(",", 1)]
            code, memo = normalize_student_code(parts[0]), (parts[1] if len(parts) > 1 else "")[:40]
            if not 4 <= len(code) <= 32:
                bad.append(parts[0][:20])
                continue
            if query("SELECT 1 FROM student_codes WHERE code = ?", (code,), one=True):
                dup.append(code)
                continue
            execute("INSERT INTO student_codes (class_id, code, memo) VALUES (?, ?, ?)", (cid, code, memo))
            added += 1
        audit("student_codes_add", f"class:{cid} n:{added}")
        if added:
            flash(f"코드 {added}개를 등록했어요.", "ok")
        if dup:
            flash(f"이미 등록된 코드 {len(dup)}개는 건너뛰었어요: {', '.join(dup[:5])}{' …' if len(dup) > 5 else ''}", "error")
        if bad:
            flash(f"영문 및 숫자 4~32자가 아닌 줄 {len(bad)}개는 건너뛰었어요: {', '.join(bad[:5])}", "error")
        if not (added or dup or bad):
            flash("붙여넣은 코드가 없어요.", "error")
    elif action == "generate":
        n = max(1, min(200, request.form.get("count", type=int) or 0))
        for _ in range(n):
            execute("INSERT INTO student_codes (class_id, code) VALUES (?, ?)", (cid, new_student_code()))
        audit("student_codes_generate", f"class:{cid} n:{n}")
        flash(f"코드 {n}개를 만들었어요. 'CSV 다운로드'로 받아 행정 시스템에 넣어 주세요.", "ok")
    elif action == "delete":
        ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
        n = 0
        for i in ids:
            n += get_db().execute("DELETE FROM student_codes WHERE id = ? AND class_id = ? AND student_id IS NULL", (i, cid)).rowcount
        get_db().commit()
        audit("student_codes_delete", f"class:{cid} n:{n}")
        flash(f"쓰지 않은 코드 {n}개를 삭제했어요.", "ok")
    return back


@bp.route("/classes/<int:cid>/codes.csv")
@staff_required
def class_codes_csv(cid):
    cls = _get_class(cid)
    rows = query("""SELECT c.code, c.memo, s.name, s.student_no, c.used_at FROM student_codes c
                    LEFT JOIN students s ON s.id = c.student_id WHERE c.class_id = ? ORDER BY c.id""", (cid,))
    return _csv_response(f"student-codes-class{cid}.csv", ["코드", "메모", "가입한 학생", "아이디", "가입 시각"],
                         [[r["code"], r["memo"], r["name"] or "", r["student_no"] or "", r["used_at"] or ""] for r in rows])


@bp.route("/classes/<int:cid>/joincode", methods=["POST"])
@staff_required
def class_joincode(cid):
    _get_class(cid)
    action = request.form.get("action")
    if action == "regen":
        execute("UPDATE classes SET join_code = ? WHERE id = ?", (new_join_code(join_code_taken), cid))
        flash("새 가입 코드를 발급했어요. 이전 코드는 사용할 수 없어요.", "ok")
    elif action in ("open", "close"):
        execute("UPDATE classes SET join_open = ? WHERE id = ?", (1 if action == "open" else 0, cid))
        flash("가입을 다시 받아요." if action == "open" else "가입 받기를 멈췄어요.", "ok")
    audit("joincode_" + (action or "unknown"), f"class:{cid}")
    return redirect(url_for("teacher.class_detail", cid=cid))


def _approve(req):
    """가입 신청 1건 승인. 성공하면 None, 실패하면 사유 문자열."""
    if query("SELECT 1 FROM users WHERE username = ?", (req["student_no"],), one=True):
        return f"{req['name']}({req['student_no']}): 이미 같은 아이디의 계정이 있어요."
    if req["google_sub"] and query("SELECT 1 FROM users WHERE google_sub = ?", (req["google_sub"],), one=True):
        return f"{req['name']}({req['student_no']}): 이 Google 계정은 이미 다른 계정에 연결돼 있어요."
    student = query("SELECT * FROM students WHERE student_no = ?", (req["student_no"],), one=True)
    if student is None:
        sid = execute("INSERT INTO students (class_id, name, student_no) VALUES (?, ?, ?)",
                      (req["class_id"], req["name"], req["student_no"]))
    elif not student["active"]:
        return f"{req['name']}({req['student_no']}): 퇴원 처리된 학생이에요. 학생 정보에서 재원으로 바꾼 뒤 승인해 주세요."
    else:
        sid = student["id"]  # 선생님이 미리 등록해 둔 명단과 연결 (반·이름은 명단 기준)
    execute("""INSERT INTO users (role, username, nickname, password_hash, student_id, google_sub, google_email, need_diag)
               VALUES ('student', ?, ?, ?, ?, ?, ?, 2)""",
            (req["student_no"], generate_nickname(nickname_taken), req["password_hash"], sid,
             req["google_sub"], req["google_email"]))
    execute("DELETE FROM signup_requests WHERE id = ?", (req["id"],))
    audit("signup_approve", f"student:{sid} consent:{req['consent_at']}")
    return None


@bp.route("/signups", methods=["GET", "POST"])
@staff_required
def signups():
    if request.method == "POST":
        action = request.form.get("action")
        if action == "approve_all":
            ids = [r["id"] for r in query("SELECT id FROM signup_requests")]
        else:
            ids = [int(x) for x in request.form.getlist("ids") if x.isdigit()]
        reqs = [r for r in (query("SELECT * FROM signup_requests WHERE id = ?", (i,), one=True) for i in ids) if r]
        if action in ("approve", "approve_all"):
            errors = [e for e in (_approve(r) for r in reqs) if e]
            done = len(reqs) - len(errors)
            if done:
                flash(f"{done}명을 승인했어요.", "ok")
            for e in errors[:10]:
                flash(e, "error")
        elif action == "reject":
            for r in reqs:
                execute("DELETE FROM signup_requests WHERE id = ?", (r["id"],))
                audit("signup_reject", f"request:{r['id']} no:{r['student_no']}")
            flash(f"{len(reqs)}건을 거절했어요. 신청 정보는 삭제했어요.", "ok")
        return redirect(url_for("teacher.signups"))
    rows = query("""SELECT r.*, c.name AS class_name, s.name AS roster_name, s.class_id AS roster_class_id,
                           rc.name AS roster_class_name
                    FROM signup_requests r JOIN classes c ON c.id = r.class_id
                    LEFT JOIN students s ON s.student_no = r.student_no
                    LEFT JOIN classes rc ON rc.id = s.class_id
                    ORDER BY c.name, r.created_at""")
    return render_template("teacher/signups.html", requests=rows)


# ---------- 감사 로그 ----------

@bp.route("/audit")
@teacher_required
def audit_log():
    page = _page()
    total = query("SELECT COUNT(*) AS n FROM audit_log", one=True)["n"]
    rows = query("SELECT * FROM audit_log ORDER BY id DESC LIMIT ? OFFSET ?",
                 (PAGE_SIZE * 2, (page - 1) * PAGE_SIZE * 2))
    return render_template("teacher/audit.html", rows=rows, page=page,
                           pages=max(1, math.ceil(total / (PAGE_SIZE * 2))))


BLAST_PER_DAY = 5
BLAST_NUMBERS_PER_DAY = 10000


@bp.route("/sms", methods=["GET", "POST"])
@staff_required
def parent_sms():
    """학부모 전체 문자: 내용 하나를 고른 반이나 학생의 학부모에게 보낸다 (센드엠). 먼저 '확인'으로 인원과 요금을 본 뒤 발송한다."""
    import exams
    import sendm
    from flask import current_app
    classes = [dict(r, students=[]) for r in query("SELECT id, name FROM classes WHERE archived = 0 AND is_test = 0 ORDER BY name")]
    by_cls = {c["id"]: c for c in classes}
    for r in query("""SELECT s.id, s.name, s.class_id, s.parent_phone_enc, s.sms_ok FROM students s
                      WHERE s.active = 1 ORDER BY s.name"""):
        if r["class_id"] in by_cls:
            phone = decrypt(r["parent_phone_enc"])
            by_cls[r["class_id"]]["students"].append({"id": r["id"], "name": r["name"], "phone": phone,
                                                      "state": "수신미동의" if not r["sms_ok"] else ("연락처없음" if not phone else "")})
    body = request.form.get("body", "").replace("\r\n", "\n").strip()
    pick_all = request.form.get("all") == "1"
    pick_cls = {int(x) for x in request.form.getlist("cls") if x.isdigit()}
    pick_sid = {int(x) for x in request.form.getlist("sid") if x.isdigit()}
    pv = None
    if request.method == "POST":
        chosen = [s for c in classes for s in c["students"] if pick_all or c["id"] in pick_cls or s["id"] in pick_sid]
        seen, to, dup = set(), [], 0
        for s in chosen:
            if s["state"]:
                continue
            d = "".join(ch for ch in s["phone"] if ch.isdigit())
            if d in seen:
                dup += 1
                continue
            seen.add(d)
            to.append((s["id"], d))
        nbytes = exams.sms_bytes(body)
        long_ = nbytes > 90
        pv = {"n": len(to), "off": sum(1 for s in chosen if s["state"] == "수신미동의"), "nophone": sum(1 for s in chosen if s["state"] == "연락처없음"),
              "dup": dup, "bytes": nbytes, "kind": "장문" if long_ else "단문", "cost": f"{len(to) * (33 if long_ else 11):,}"}
        err = "내용을 입력해 주세요." if not body else "2000바이트를 넘었어요." if nbytes > 2000 else "받는 사람을 선택해 주세요." if not chosen else \
            "발송할 수 있는 번호가 없어요." if not to else ""
        if err:
            flash(err, "error")
        elif request.form.get("do") == "send":
            if not sendm.ready():
                abort(404)
            # 유료 발송의 하루 한도: 한 사람이 BLAST_PER_DAY 번, 모두 합쳐 번호 BLAST_NUMBERS_PER_DAY 개 (계정이 털려도 여기서 멈춘다)
            today = query("""SELECT COALESCE(SUM(by_user = ?), 0) AS mine, COALESCE(SUM(n), 0) AS n FROM sms_blast
                             WHERE created_at >= date('now', 'localtime')""", (g.user["id"],), one=True)
            if request.form.get("expect") != str(len(to)):
                flash("받는 사람이 바뀌었어요. 다시 확인해 주세요.", "error")
            elif today["mine"] >= BLAST_PER_DAY or today["n"] + len(to) > BLAST_NUMBERS_PER_DAY:
                audit("sms_blast_limit", f"n:{len(to)}")
                flash(f"전체 문자는 하루에 한 사람 {BLAST_PER_DAY}번, 모두 합쳐 {BLAST_NUMBERS_PER_DAY:,}건까지 보내요. 내일 다시 보내 주세요.", "error")
            else:
                bid = execute("INSERT INTO sms_blast (body, n, by_user) VALUES (?, ?, ?)", (body, len(to), g.user["id"]))
                jobs = [{"phone": "#".join(d for _, d in to[i:i + 1000]), "text": body, "request_id": f"b{bid}-{i // 1000}", "mock_id": 0,
                         "student_ids": [sid for sid, _ in to[i:i + 1000]], "kind": f"b{bid}", "by_user": g.user["id"]} for i in range(0, len(to), 1000)]
                sendm.dispatch(jobs, current_app.config["DATABASE"])
                audit("sms_blast", f"blast:{bid} n:{len(to)}")
                flash(f"{len(to)}개 번호로 발송하고 있어요.", "ok")
                return redirect(url_for("teacher.parent_sms"))
    for c in classes:
        c["picked"] = sum(1 for s in c["students"] if s["id"] in pick_sid)
    blasts = query("""SELECT b.*, u.display_name AS who, (SELECT SUM(ok) FROM sms_log l WHERE l.mock_id = 0 AND l.kind = 'b' || b.id) AS ok,
                             (SELECT COUNT(*) FROM sms_log l WHERE l.mock_id = 0 AND l.kind = 'b' || b.id) AS n_log
                      FROM sms_blast b LEFT JOIN users u ON u.id = b.by_user ORDER BY b.id DESC LIMIT 20""")
    return render_template("teacher/sms.html", classes=classes, total=sum(len(c["students"]) for c in classes), body=body, pick_all=pick_all,
                           pick_cls=pick_cls, pick_sid=pick_sid, pv=pv, can_send=sendm.ready(), blasts=blasts)
