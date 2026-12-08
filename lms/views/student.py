"""학생 화면: 홈, 공지, 자료, 강의 영상, 내 성적, Q&A 게시판.
성적·자료·공지·영상은 본인/본인 반으로 제한한다. Q&A 게시판은 학습질문만 전체 공개(작성자는 닉네임)하고,
행정문의는 본인과 선생님만 본다."""
import os
import re
from datetime import date, datetime, timedelta

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template, request,
                   send_file, session, url_for)

import consult
from content import MAX_FOLLOWUPS, NOTICE_TAGS, QUESTION_TYPES
from taskkit import UNITS
from db import execute, query
from engagement import record_visit, streak_info
from security import IMAGE_EXTS, audit, delete_file, login_required, save_upload, student_required

bp = Blueprint("student", __name__, url_prefix="/s")


@bp.before_request
def _track_visit():
    user = g.get("user")
    if user is not None and user["role"] == "student" and not user["must_change_pw"]:
        record_visit(user["id"])


def _me():
    s = query("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id = s.class_id
                 WHERE s.id = ? AND s.active = 1""", (g.user["student_id"],), one=True)
    if s is None:
        abort(403)
    return s


def _visible_videos(class_id):
    return query("""SELECT * FROM videos WHERE class_id = ?
                    AND (expires_on IS NULL OR expires_on >= date('now', 'localtime'))
                    ORDER BY created_at DESC""", (class_id,))


@bp.route("/")
@student_required
def home():
    me = _me()
    notices = query("SELECT * FROM notices WHERE class_id = ? ORDER BY created_at DESC LIMIT 5", (me["class_id"],))
    questions = query("SELECT * FROM questions WHERE student_id = ? ORDER BY created_at DESC LIMIT 5", (me["id"],))
    cast = query("SELECT id, title, created_at FROM casts ORDER BY created_at DESC LIMIT 1", one=True)
    # 알림 (최근 7일): 1:1 첨삭 답변, 시험지 첨삭 완료, 내 질문의 답변, 새 수업 기록
    week = "datetime('now', 'localtime', '-7 days')"
    news = query(f"""SELECT
        (SELECT COUNT(*) FROM feedback_threads WHERE user_id = ? AND unread = 1) AS feedback,
        (SELECT COUNT(*) FROM exam_papers WHERE student_id = ? AND status = 'done' AND reviewed_at >= {week}) AS papers,
        (SELECT COUNT(DISTINCT a.question_id) FROM answers a JOIN questions q ON q.id = a.question_id
           WHERE q.student_id = ? AND q.qtype = '학습질문' AND a.created_at >= {week}) AS answers,
        (SELECT COUNT(DISTINCT a.question_id) FROM answers a JOIN questions q ON q.id = a.question_id
           WHERE q.student_id = ? AND q.qtype = '학습상담' AND a.created_at >= {week}) AS consults,
        (SELECT COUNT(DISTINCT a.question_id) FROM answers a JOIN questions q ON q.id = a.question_id
           WHERE q.student_id = ? AND q.qtype = '행정문의' AND a.created_at >= {week}) AS inquiries,
        (SELECT COUNT(*) FROM lessons WHERE class_id = ? AND created_at >= {week}) AS lessons""",
                 (g.user["id"], me["id"], me["id"], me["id"], me["id"], me["class_id"]), one=True)
    # 앱과 휴대폰 브라우저는 같은 홈을 본다 (운영자 결정 2026-11-29). PC 는 넓은 화면용 홈
    if re.search(r"THeduApp/|Mobi|Android|iPhone", request.user_agent.string or "") or request.args.get("view") == "app":
        return render_template("student/app_home.html", me=me, a=app_home(me), news=news)
    return render_template("student/home.html", me=me, a=app_home(me), notices=notices, questions=questions, cast=cast, news=news)


def app_home(me):
    """앱 홈(docs/app_design/README.md): 지금 수업, 숫자 4칸, 기능 12개 알림 숫자, 최근 시험, 조교 답변, 공지·영상 한 줄."""
    import json
    from datetime import datetime

    import analysis
    import progress
    import sysdata
    from views.care import parent_report
    from views.study import class_slots, dday_info, my_slots
    uid, sid = g.user["id"], me["id"]
    hm, wd = datetime.now().strftime("%H:%M"), date.today().weekday()
    slots = my_slots(uid) or class_slots(me["class_id"])                  # 내 시간표가 없으면 반 시간표
    today = sorted((s for s in slots if s["weekday"] == wd), key=lambda s: s["starts"])
    now = next((s for s in today if s["starts"] <= hm < s["ends"]), None)
    nxt = next((s for s in today if s["starts"] > hm), None)
    focus = progress.daily(uid, 1)[0]["total"]              # 오늘 공부 시간: 명상, 직접 측정, 퀴즈, 영단어를 모두 더한 분
    code = sysdata.code_of_student(sid)
    sent = {r["tkey"] for r in query("SELECT tkey FROM task_photos WHERE student_id = ? AND rejected_at IS NULL", (g.user["student_id"],))}   # 확인 대기와 확인 완료 모두   # OMR 사진을 낸 과제는 남은 과제가 아니다
    tasks_left = sum(1 for t in sysdata.tasks(code) if t["submit"] not in ("O", "o", "제출", "완료", "1") and t["key"] not in sent)
    # 이번 주 오답: 종류마다 가장 최근 회차에서, 틀린 문항 중 이유를 아직 고르지 않은 것. 지난 회차는 세지 않는다
    done = {(r["mock_id"], r["item_no"]) for r in query("SELECT mock_id, item_no FROM wrong_notes WHERE user_id = ? AND reasons != ''", (uid,))}
    latest = {}
    for e in query("""SELECT e.mock_id, e.answers, m.answer_key, m.round_no, b.kind FROM mock_entries e
                      JOIN mocks m ON m.id = e.mock_id JOIN books b ON b.id = m.book_id
                      WHERE e.user_id = ? AND e.mode = 'answers' AND e.score IS NOT NULL AND m.open = 1""", (uid,)):
        if e["kind"] not in latest or e["round_no"] > latest[e["kind"]]["round_no"]:
            latest[e["kind"]] = e
    wrong_open = sum(1 for e in latest.values() for no in analysis.wrong_items(e["answers"], json.loads(e["answer_key"]))
                     if (e["mock_id"], no) not in done)
    vd = query("SELECT * FROM vocab_days WHERE user_id = ? AND day = ?", (uid, date.today().isoformat()), one=True)
    vocab = 20 if vd and vd["done_at"] else 0
    if vd and not vd["done_at"]:
        from views.games import _vocab_progress
        p = _vocab_progress(vd)
        vocab = p["done"] if p else 0
    unread = query("""SELECT COUNT(*) AS n FROM notices n WHERE n.class_id = ? AND n.created_at >= date('now', 'localtime', '-30 days')
                      AND NOT EXISTS (SELECT 1 FROM notice_reads r WHERE r.notice_id = n.id AND r.user_id = ?)""", (me["class_id"], uid), one=True)["n"]
    answered = query("""SELECT COUNT(DISTINCT a.question_id) AS n FROM answers a JOIN questions q ON q.id = a.question_id
                        WHERE q.student_id = ? AND a.created_at >= datetime('now', 'localtime', '-7 days')""", (sid,), one=True)["n"]
    rep = parent_report(sid, limit=12)
    exam = None
    if rep["last"]:
        same = [e for e in rep["exams"] if e["kind"] == rep["last"]["kind"]][:6][::-1]       # 오래된 것 → 최근
        exam = {"last": rep["last"], "pts": [e["rate"] for e in same], "avg": [round(100 * e["avg"] / e["full"]) if e["full"] and e["avg"] is not None else None for e in same]}
    reply = query("""SELECT a.body, q.title, q.id FROM answers a JOIN questions q ON q.id = a.question_id
                     WHERE q.student_id = ? ORDER BY a.created_at DESC LIMIT 1""", (sid,), one=True)
    notice = query("SELECT * FROM notices WHERE class_id = ? ORDER BY pinned DESC, created_at DESC LIMIT 1", (me["class_id"],), one=True)
    video = next(iter(_visible_videos(me["class_id"])), None)
    return {"dday": dday_info(), "now": now, "next": nxt, "focus": focus, "streak": progress.streak(uid), "tasks": tasks_left, "wrong": wrong_open, "vocab": vocab,
            "timing": progress.timer_elapsed(uid) is not None,           # 내 공부에서 직접 재는 중
            "badge": {"notice": unread, "task": tasks_left, "chat": answered},
            "exam": exam, "reply": reply, "notice": notice, "video": video, "has_code": bool(code)}


@bp.route("/notices")
@student_required
def notices():
    me = _me()
    tag = request.args.get("tag", "")
    if tag not in NOTICE_TAGS:
        tag = ""
    q = request.args.get("q", "").strip()[:50]
    sql = """SELECT n.*, (SELECT COUNT(*) FROM notice_likes l WHERE l.notice_id = n.id) AS likes
             FROM notices n WHERE n.class_id = ?"""
    args = [me["class_id"]]
    if tag:
        sql += " AND n.tag = ?"
        args.append(tag)
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        sql += " AND (n.title LIKE ? ESCAPE '\\' OR n.body LIKE ? ESCAPE '\\')"
        args += [like, like]
    sql += " ORDER BY n.textbook, n.created_at DESC" if tag == "정오" else " ORDER BY n.pinned DESC, n.created_at DESC"
    rows = query(sql, tuple(args))
    return render_template("student/notices.html", me=me, notices=rows, tag=tag, tags=NOTICE_TAGS, q=q)


@bp.route("/notices/<int:nid>")
@student_required
def notice_detail(nid):
    me = _me()
    n = query("SELECT * FROM notices WHERE id = ? AND class_id = ?", (nid, me["class_id"]), one=True)
    if n is None:
        abort(404)
    execute("INSERT OR IGNORE INTO notice_reads (notice_id, user_id) VALUES (?, ?)", (nid, g.user["id"]))
    seen = session.get("seen_notices", [])
    if nid not in seen:  # 같은 로그인에서는 한 번만 조회수에 센다
        execute("UPDATE notices SET views = views + 1 WHERE id = ?", (nid,))
        session["seen_notices"] = (seen + [nid])[-100:]
        n = query("SELECT * FROM notices WHERE id = ?", (nid,), one=True)
    likes = query("SELECT COUNT(*) AS c FROM notice_likes WHERE notice_id = ?", (nid,), one=True)["c"]
    liked = query("SELECT 1 FROM notice_likes WHERE notice_id = ? AND user_id = ?", (nid, g.user["id"]), one=True)
    readers = query("SELECT COUNT(*) AS c FROM notice_reads WHERE notice_id = ?", (nid,), one=True)["c"]
    return render_template("student/notice_detail.html", n=n, likes=likes, liked=bool(liked), readers=readers)


@bp.route("/notices/<int:nid>/like", methods=["POST"])
@student_required
def notice_like(nid):
    me = _me()
    if query("SELECT 1 FROM notices WHERE id = ? AND class_id = ?", (nid, me["class_id"]), one=True) is None:
        abort(404)
    # 확인은 한 번 누르면 끝이다(취소 없음). 그 공지의 읽음 표시도 함께 남겨 알림 숫자에서 빠지게 한다 (2026-11-30 운영자 결정)
    execute("INSERT OR IGNORE INTO notice_likes (notice_id, user_id) VALUES (?, ?)", (nid, g.user["id"]))
    execute("INSERT OR IGNORE INTO notice_reads (notice_id, user_id) VALUES (?, ?)", (nid, g.user["id"]))
    return redirect(url_for("student.notice_detail", nid=nid))


ERASE_TITLE = "개인정보 삭제 요청"


@bp.route("/erase-request", methods=["POST"])
@student_required
def erase_request():
    """개인정보 삭제 요청: 행정문의로 남겨 선생님과 조교가 확인한 뒤 학생 화면의 영구 삭제로 지운다."""
    me = _me()
    old = query("SELECT id FROM questions WHERE student_id = ? AND title = ? AND status = 'open'", (me["id"], ERASE_TITLE), one=True)
    if old:
        flash("이미 요청했어요. 선생님이 확인하고 있어요.", "ok")
        return redirect(url_for("student.question_detail", qid=old["id"]))
    qid = execute("INSERT INTO questions (student_id, title, body, qtype) VALUES (?, ?, ?, '행정문의')",
                  (me["id"], ERASE_TITLE, "계정과 모든 기록(성적, 질문, 사진, 공부 기록)을 지워 주세요."))
    audit("erase_request", f"student:{me['id']} question:{qid}")
    flash("삭제를 요청했어요. 선생님이 확인한 뒤 삭제해요.", "ok")
    return redirect(url_for("student.question_detail", qid=qid))


@bp.route("/materials")
@student_required
def materials():
    me = _me()
    rows = query("""SELECT m.*, f.original_name, f.size FROM materials m JOIN files f ON f.id = m.file_id
                    WHERE m.class_id = ? ORDER BY m.created_at DESC""", (me["class_id"],))
    return render_template("student/materials.html", me=me, materials=rows)


@bp.route("/videos")
@student_required
def videos():
    me = _me()
    return render_template("student/videos.html", me=me, videos=_visible_videos(me["class_id"]))


def has_kind(omr, kind):
    return any(o["kind"] == kind for o in omr)


@bp.route("/scores")
@student_required
def scores():
    me = _me()
    import sysdata
    code = sysdata.code_of_student(me["id"])
    # 복테·모의고사 (OMR로 올라온 결과): 학부모 리포트와 같은 숫자
    from views.care import parent_report, rate_chart
    omr = []
    season = parent_report(me["id"], limit=200)["exams"]                # 시즌 전체
    for kind in ("복습 테스트", "모의고사"):
        ex = [e for e in season if e["kind"] == kind]
        if ex:
            omr.append({"kind": kind, "exams": ex, "chart": rate_chart(ex)})
    import analysis
    kind = analysis.kind_arg(request.args.get("kind"), omr[0]["kind"] if omr else "복습 테스트")   # 탭: 복습 테스트 / 모의고사
    counts = {o["kind"]: len(o["exams"]) for o in omr}
    # 누적 학습 유형(같은 종류의 시험끼리)과 최근 6회 단원별 정답률: 한 회차의 것이 아니라 여기에 둔다 (27차)
    import exams
    from views.care import weak_card
    prof = exams.classify_profile([h for h in exams.history(me["id"]) if h["mock"].get("kind") == kind]) if has_kind(omr, kind) else None
    units, weak = weak_card(me["id"], kind=kind)
    return render_template("student/scores.html", me=me, code=code, prof=prof, units=units, weak=weak, sys_scores=sysdata.scores(code), fmt=sysdata.fmt,
                           wrong_nos=lambda s: re.findall(r"\d+", s or ""),      # 조교 시스템의 '틀린문항' 글에서 번호만
                           omr=[o for o in omr if o["kind"] == kind], kind=kind, kind_counts=counts, has_omr=bool(omr))


# ---------- Q&A 게시판 ----------

QUESTIONS_PER_PAGE = 10
# 학습질문은 공개, 행정문의는 작성자 본인만 (선생님은 강사 화면에서 모두 봄)
REPORT_REASONS = ("욕설이나 비방", "광고나 도배", "개인정보 노출", "수업과 무관한 글", "기타")


def _visible(me_id):
    """내가 볼 수 있는 질문: 내 글은 모두. 남의 글은 학습질문 가운데 숨김 처리되지 않았고, 내가 신고하지 않았고, 내가 차단한 학생의 글이 아닌 것.
    me_id 는 DB 에서 온 학생 번호(정수)라 SQL 에 그대로 넣는다."""
    m = int(me_id)
    return f"""(q.student_id = {m} OR (q.qtype = '학습질문' AND q.hidden = 0
            AND NOT EXISTS (SELECT 1 FROM question_reports r WHERE r.question_id = q.id AND r.student_id = {m})
            AND NOT EXISTS (SELECT 1 FROM question_blocks b WHERE b.student_id = {m} AND b.blocked_id = q.student_id)))"""
_PUBLIC_QUESTION_SELECT = """
    SELECT q.id, q.title, q.body, q.image_id, q.qtype, q.status, q.created_at, q.assignee_id, q.rating,
           (SELECT COALESCE(NULLIF(x.display_name, ''), x.username) FROM users x WHERE x.id = q.assignee_id) AS assignee_name,
           CASE WHEN u.id IS NULL THEN '탈퇴한 학생' ELSE COALESCE(u.nickname, '익명') END AS nickname, q.hidden, q.student_id,
           (SELECT COUNT(*) FROM answers WHERE question_id = q.id) AS answer_count,
           (SELECT COUNT(*) FROM followups WHERE question_id = q.id) AS followup_count,
           (q.student_id = ?) AS is_mine
    FROM questions q LEFT JOIN users u ON u.student_id = q.student_id"""


WEEK_BEST = 3


def _week_best():
    """이번 주(월요일부터) 가장 많이 본 학습질문. 한 사람이 하루 한 번만 센다."""
    monday = (date.today() - timedelta(days=date.today().weekday())).isoformat()
    return query(f"""SELECT q.id, q.title, q.status, COUNT(*) AS views,
                            (SELECT COUNT(*) FROM answers WHERE question_id = q.id) AS answer_count
                     FROM question_views v JOIN questions q ON q.id = v.question_id
                     WHERE v.day >= ? AND q.qtype = '학습질문' AND q.hidden = 0
                     GROUP BY q.id HAVING views >= 2 ORDER BY views DESC, q.created_at DESC LIMIT {WEEK_BEST}""", (monday,))


MAX_PHOTOS = 3


def _upload_image(required):
    img = request.files.get("image")
    if not img or not img.filename:
        if required:
            raise ValueError("학습질문은 문제(와 해설) 사진을 꼭 첨부해 주세요.")
        return None
    return save_upload(img, IMAGE_EXTS)


def _upload_images(required):
    """질문 사진 여러 장 (최대 3장). 저장한 파일 id 목록."""
    imgs = [f for f in request.files.getlist("image") if f and f.filename]
    if not imgs:
        if required:
            raise ValueError("학습질문은 문제(와 해설) 사진을 꼭 첨부해 주세요.")
        return []
    if len(imgs) > MAX_PHOTOS:
        raise ValueError(f"사진은 {MAX_PHOTOS}장까지 올릴 수 있어요.")
    saved = []
    try:
        for f in imgs:
            saved.append(save_upload(f, IMAGE_EXTS))
    except ValueError:
        for fid in saved:
            delete_file(fid)
        raise
    return saved


_BOARD = {"학습상담": "student.consults", "행정문의": "student.inquiries"}     # 게시판 밖에 따로 둔 두 메뉴


QUESTIONS_PER_DAY = 50   # 학습질문, 학습상담, 행정문의를 합쳐 한 학생이 하루에 올리는 글 (디스크와 게시판 도배 대비, 운영자 결정 2026-12-08)


@bp.route("/consult", endpoint="consults", methods=["GET", "POST"])
@bp.route("/inquiry", endpoint="inquiries", methods=["GET", "POST"])
@bp.route("/questions", methods=["GET", "POST"])
@student_required
def questions():
    """Q&A 게시판(/questions, 학습질문만), 학습상담(/consult), 행정문의(/inquiry). 같은 표와 화면 틀을 쓰고, 뒤의 둘은 본인 글만 보인다."""
    me = _me()
    kind = {v: k for k, v in _BOARD.items()}.get(request.endpoint, "")
    cons = bool(kind)                                                 # 본인 글만 보는 메뉴
    types = [kind or "학습질문"]
    if not cons and request.args.get("qtype") in _BOARD:              # 옛 주소
        return redirect(url_for(_BOARD[request.args["qtype"]], ask=request.args.get("ask")))
    draft, form_err = None, None
    if request.method == "POST":
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        qtype = kind or request.form.get("qtype", "")
        unit = request.form.get("unit", "")
        unit = unit if qtype == "학습질문" and unit in UNITS else ""
        draft = {"title": title, "body": body, "qtype": qtype, "unit": unit}
        if qtype not in types:
            form_err = ("qtype", "질문 유형을 선택해 주세요.")
        elif query("SELECT COUNT(*) AS n FROM questions WHERE student_id = ? AND created_at >= date('now', 'localtime')",
                   (me["id"],), one=True)["n"] >= QUESTIONS_PER_DAY:
            form_err = ("title", f"질문은 하루 {QUESTIONS_PER_DAY}개까지 올릴 수 있어요.")
        elif not title:
            form_err = ("title", "제목을 입력해 주세요.")
        elif not body:
            form_err = ("body", "내용을 입력해 주세요.")
        elif len(title) > 120 or len(body) > 5000:
            form_err = ("body", "제목은 120자, 내용은 5000자 이내로 입력해 주세요.")
        elif qtype == "학습상담" and request.form.get("assignee") and \
                request.form.get("assignee", type=int) not in {t["id"] for t in consult.assistants()}:
            form_err = ("qtype", "상담 조교를 다시 선택해 주세요.")
        else:
            try:
                photos = _upload_images(required=qtype == "학습질문")
            except ValueError as e:
                form_err = ("image", str(e) + " 작성한 내용은 그대로 남아 있어요.")
            else:
                assignee = request.form.get("assignee", type=int) if qtype == "학습상담" else None
                qid = execute("INSERT INTO questions (student_id, title, body, image_id, qtype, assignee_id, unit) VALUES (?, ?, ?, ?, ?, ?, ?)",
                              (me["id"], title, body, photos[0] if photos else None, qtype, assignee or None, unit))
                for pos, fid in enumerate(photos[1:], start=2):
                    execute("INSERT INTO question_images (question_id, file_id, pos) VALUES (?, ?, ?)", (qid, fid, pos))
                audit("question_create", f"question:{qid}")
                flash({"학습상담": "상담을 등록했어요.", "행정문의": "문의를 등록했어요."}.get(kind, "질문을 등록했어요."), "ok")
                return redirect(url_for("student.question_detail", qid=qid, posted=1))
    view = "mine" if cons else request.args.get("view") if request.args.get("view") in ("mine", "scrap") else "all"
    qtype = request.args.get("qtype", "")
    q = request.args.get("q", "").strip()[:50]
    try:
        page = max(1, int(request.args.get("page", 1)))
    except ValueError:
        page = 1
    where, args = [_visible(me["id"]), f"q.qtype = '{types[0]}'"], []
    if view == "mine":
        where.append("q.student_id = ?")
        args.append(me["id"])
        if request.args.get("status") in ("open", "answered"):        # 내 질문: 답변 완료 / 대기만
            where.append("q.status = ?")
            args.append(request.args["status"])
    if view == "scrap":                                               # 내가 스크랩한 질문
        where.append("q.id IN (SELECT question_id FROM question_scraps WHERE user_id = ?)")
        args.append(g.user["id"])
    if qtype in types:
        where.append("q.qtype = ?")
        args.append(qtype)
    if q:
        where.append("(q.title LIKE ? OR q.body LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    where_sql = " AND ".join(where)
    total = query(f"SELECT COUNT(*) AS n FROM questions q WHERE {where_sql}", args, one=True)["n"]
    rows = query(f"""{_PUBLIC_QUESTION_SELECT} WHERE {where_sql}
                     ORDER BY q.created_at DESC LIMIT ? OFFSET ?""",
                 [me["id"]] + args + [QUESTIONS_PER_PAGE, (page - 1) * QUESTIONS_PER_PAGE])
    faqs = query("""SELECT id, title FROM questions WHERE faq = 1 AND qtype = '학습질문' AND hidden = 0
                    ORDER BY created_at DESC LIMIT 20""") if page == 1 and not q and not cons else []
    best = _week_best() if page == 1 and not q and view == "all" and qtype in ("", "학습질문") and not cons else []
    # 문항 불러오기: 시험 분석에서 볼 수 있는 회차 중 문항 그림이 있는 것 → 그 그림 위에 필기해서 질문 (views/items.py)
    from views.books import _accessible_mocks
    from views.items import enabled as items_on, exam_label
    have = {}
    for r in (query("SELECT mock_id, item_no FROM mock_item_images ORDER BY item_no") if items_on() else []):
        have.setdefault(r["mock_id"], []).append(r["item_no"])
    pick = [] if cons else [{"id": m["id"], "label": exam_label(m), "nos": have[m["id"]]} for m in _accessible_mocks() if m["id"] in have]
    item = None
    pm, pn = request.args.get("mock", type=int), request.args.get("item", type=int)
    sel = next((p for p in pick if p["id"] == pm), None)
    if sel and pn in sel["nos"]:
        item = {"mock": pm, "no": pn, "label": sel["label"], "src": url_for("items.image", mid=pm, no=pn)}
        if not draft:
            draft = {"title": f"[{sel['label']} {pn}번] ", "body": "", "qtype": "학습질문", "unit": ""}
    return render_template("student/questions.html", me=me, questions=rows, view=view, q=q, page=page, faqs=faqs, pick=pick, item=item,
                           qtype=qtype, qtypes=types, cons=cons, kind=kind, units=UNITS, draft=draft, form_err=form_err, best=best, tas=consult.ta_cards(),
                           pages=max(1, -(-total // QUESTIONS_PER_PAGE)), total=total), 400 if form_err else 200


def _get_visible_question(qid, me):
    q = query(f"{_PUBLIC_QUESTION_SELECT} WHERE q.id = ? AND {_visible(me['id'])}", (me["id"], qid), one=True)
    if q is None:
        abort(404)
    return q


def question_thread(qid):
    """선생님 답변과 학생 추가 질문을 시간순으로 합친 대화."""
    items = [dict(r, kind="answer") for r in
             query("""SELECT a.id, a.author_id, a.body, a.created_at, NULL AS image_id, u.role AS author_role,
                             u.display_name AS author_name,
                             a.id = (SELECT MIN(x.id) FROM answers x WHERE x.question_id = a.question_id) AS is_main
                      FROM answers a LEFT JOIN users u ON u.id = a.author_id
                      WHERE a.question_id = ?""", (qid,))]
    items += [dict(r, kind="followup") for r in
              query("SELECT body, created_at, image_id FROM followups WHERE question_id = ?", (qid,))]
    items.sort(key=lambda r: r["created_at"])
    # 메인 답변 → 추가 질문과 그 뒤에 달린 답변 → 추가 질문 전에 달린 부가 답변.
    # 부가 답변이 사이에 끼어 추가 질문이 메인 답변에서 멀어지지 않게 한다.
    main = [r for r in items if r["kind"] == "answer" and r["is_main"]]
    rest = [r for r in items if r not in main]
    first_fu = next((i for i, r in enumerate(rest) if r["kind"] == "followup"), None)
    if first_fu is not None:
        items = main + rest[first_fu:] + rest[:first_fu]
    return items


@bp.route("/questions/<int:qid>")
@student_required
def question_detail(qid):
    me = _me()
    q = _get_visible_question(qid, me)
    g.q_kind = q["qtype"]                                   # 메뉴 표시 (_nav.html)
    if not q["is_mine"]:   # 내가 쓴 질문을 내가 여는 건 세지 않는다
        execute("INSERT OR IGNORE INTO question_views (question_id, user_id, day) VALUES (?, ?, date('now', 'localtime'))",
                (qid, g.user["id"]))
    can_follow_up = q["is_mine"] and q["answer_count"] > 0 and q["followup_count"] < MAX_FOLLOWUPS
    return render_template("student/question_detail.html", me=me, q=q, thread=question_thread(qid), scrapped=_scrapped(qid), report_reasons=REPORT_REASONS,
                           can_follow_up=can_follow_up, max_followups=MAX_FOLLOWUPS)


@bp.route("/questions/<int:qid>/report", methods=["POST"])
@student_required
def question_report(qid):
    """남의 글을 신고한다. 신고한 학생에게는 그 글이 바로 안 보이고, 조교와 선생님이 확인해 숨기거나 문제 없음으로 닫는다."""
    me = _me()
    q = _get_visible_question(qid, me)
    if q["is_mine"]:
        abort(400)
    reason = request.form.get("reason", "")
    reason = reason if reason in REPORT_REASONS else "기타"
    execute("INSERT OR IGNORE INTO question_reports (question_id, student_id, reason) VALUES (?, ?, ?)", (qid, me["id"], reason))
    execute("DELETE FROM question_scraps WHERE user_id = ? AND question_id = ?", (g.user["id"], qid))
    audit("question_report", f"question:{qid}")
    from views.pwa import notify_staff
    notify_staff("질문 신고", f"{reason}: {q['title']}", url_for("teacher.question_detail", qid=qid))
    flash("신고했어요. 선생님과 조교가 확인해요. 이 글은 이제 보이지 않아요.", "ok")
    return redirect(url_for("student.questions"))


@bp.route("/questions/<int:qid>/block", methods=["POST"])
@student_required
def question_block(qid):
    """이 글을 쓴 학생을 차단한다 (그 학생의 글이 내 화면에 나오지 않는다). 계정 화면에서 풀 수 있다."""
    me = _me()
    q = _get_visible_question(qid, me)
    if q["is_mine"]:
        abort(400)
    execute("INSERT OR IGNORE INTO question_blocks (student_id, blocked_id) VALUES (?, ?)", (me["id"], q["student_id"]))
    flash("차단했어요. 이 학생의 글은 보이지 않아요. 계정 화면에서 풀 수 있어요.", "ok")
    return redirect(url_for("student.questions"))


@bp.route("/blocks/clear", methods=["POST"])
@student_required
def blocks_clear():
    execute("DELETE FROM question_blocks WHERE student_id = ?", (_me()["id"],))
    flash("차단을 모두 풀었어요.", "ok")
    return redirect(url_for("auth.change_password"))


@bp.route("/account-delete", methods=["POST"])
@student_required
def account_delete():
    """계정 삭제 (운영자 결정 2026-11-27, 유예 7일은 2026-12-08): 누르면 로그아웃되고 7일 뒤에 로그인 계정과 앱 활동(닉네임, 게임과 공부 기록,
    알림, 스크랩, 시간표)만 지운다 (security.purge_deleted). 그 안에 다시 로그인하면 취소된다 (security.login_user).
    성적, 출결, 올린 질문은 학원 기록으로 남고 질문의 작성자는 '탈퇴한 학생'으로 보인다. 가입 코드는 다시 쓸 수 있게 풀어 준다.
    성적까지 모두 지우려면 '개인정보 삭제 요청'(erase_request)을 쓴다."""
    from flask import session
    from security import DELETE_GRACE_DAYS, PW_LOCKED, confirm_password, end_sessions
    me = _me()
    if not (ok := confirm_password(request.form.get("password", ""))):
        flash(PW_LOCKED if ok is None else "비밀번호가 달라요. 계정은 그대로예요.", "error")
        return redirect(url_for("auth.change_password") + "#delete")
    audit("account_delete", f"student:{me['id']}")
    execute("UPDATE users SET delete_at = ? WHERE id = ?",
            ((datetime.now() + timedelta(days=DELETE_GRACE_DAYS)).isoformat(timespec="seconds"), g.user["id"]))
    end_sessions(g.user["id"])                                     # 다른 기기도 함께 로그아웃
    session.clear()
    flash(f"{DELETE_GRACE_DAYS}일 뒤에 계정을 삭제해요. 그 안에 다시 로그인하면 취소돼요.", "ok")
    return redirect(url_for("auth.login"))


def _scrapped(qid):
    return query("SELECT 1 FROM question_scraps WHERE user_id = ? AND question_id = ?", (g.user["id"], qid), one=True) is not None


@bp.route("/questions/<int:qid>/scrap", methods=["POST"])
@student_required
def question_scrap(qid):
    """스크랩을 켜거나 끈다 (볼 수 있는 질문만). Q&A 게시판의 스크랩 탭에 모인다."""
    _get_visible_question(qid, _me())
    if _scrapped(qid):
        execute("DELETE FROM question_scraps WHERE user_id = ? AND question_id = ?", (g.user["id"], qid))
        flash("스크랩을 해제했어요.", "ok")
    else:
        execute("INSERT OR IGNORE INTO question_scraps (user_id, question_id) VALUES (?, ?)", (g.user["id"], qid))
        flash("스크랩했어요.", "ok")
    return redirect(url_for("student.question_detail", qid=qid))


@bp.route("/questions/<int:qid>/followup", methods=["POST"])
@student_required
def question_followup(qid):
    me = _me()
    q = _get_visible_question(qid, me)
    if not q["is_mine"]:
        abort(404)
    if q["answer_count"] == 0:
        flash("선생님 답변이 달린 뒤에 추가 질문을 할 수 있어요.", "error")
    elif q["followup_count"] >= MAX_FOLLOWUPS:
        flash(f"추가 질문은 {MAX_FOLLOWUPS}번까지 할 수 있어요. 새 질문으로 올려 주세요.", "error")
    else:
        body = request.form.get("body", "").strip()
        err = None
        if not body or len(body) > 3000:
            err = "추가 질문 내용을 3000자 이내로 입력해 주세요."
        else:
            try:
                image_id = _upload_image(required=False)
            except ValueError as e:
                err = str(e) + " 작성한 내용은 그대로 남아 있어요."
        if err:   # 적은 내용을 날리지 않고 같은 화면에 그대로 돌려준다
            can_follow_up = q["answer_count"] > 0 and q["followup_count"] < MAX_FOLLOWUPS
            return render_template("student/question_detail.html", me=me, q=q, thread=question_thread(qid), scrapped=_scrapped(qid), report_reasons=REPORT_REASONS,
                                   can_follow_up=can_follow_up, max_followups=MAX_FOLLOWUPS,
                                   fu_body=body, fu_err=err), 400
        execute("INSERT INTO followups (question_id, body, image_id) VALUES (?, ?, ?)", (qid, body, image_id))
        execute("UPDATE questions SET status = 'open' WHERE id = ?", (qid,))
        audit("question_followup", f"question:{qid}")
        flash("추가 질문을 보냈어요.", "ok")
        return redirect(url_for("student.question_detail", qid=qid, posted=1) + "#thread")
    return redirect(url_for("student.question_detail", qid=qid) + "#thread")


@bp.route("/questions/<int:qid>/rate", methods=["POST"])
@student_required
def question_rate(qid):
    """학습상담 평가 (1~5점, 한 번만). 조교 고르기 화면의 평점에 들어간다."""
    me = _me()
    q = _get_visible_question(qid, me)
    score = request.form.get("rating", type=int)
    if not q["is_mine"] or q["qtype"] != "학습상담" or not q["answer_count"] or q["rating"] or score not in range(1, 6):
        abort(400)
    execute("UPDATE questions SET rating = ? WHERE id = ?", (score, qid))
    audit("consult_rate", f"question:{qid}")
    flash("평가를 남겼어요.", "ok")
    return redirect(url_for("student.question_detail", qid=qid) + "#thread")


@bp.route("/questions/<int:qid>/delete", methods=["POST"])
@student_required
def question_delete(qid):
    me = _me()
    q = query("SELECT * FROM questions WHERE id = ? AND student_id = ? AND status = 'open'",
              (qid, me["id"]), one=True)
    if q is None or query("SELECT 1 FROM answers WHERE question_id = ?", (qid,), one=True):
        abort(404)
    extra = [r["file_id"] for r in query("SELECT file_id FROM question_images WHERE question_id = ?", (qid,))]
    execute("DELETE FROM questions WHERE id = ?", (qid,))
    for fid in ([q["image_id"]] if q["image_id"] else []) + extra:
        delete_file(fid)
    flash("질문을 삭제했어요.", "ok")
    return redirect(url_for(_BOARD.get(q["qtype"], "student.questions")))


# ---------- 파일 다운로드 (강사/학생 공용, 권한 확인 후 전송) ----------

def _can_access_file(file_id):
    if g.user["role"] == "teacher":
        return True
    if g.user["role"] == "assistant":
        # 조교도 반 자료·과제 제출물·질문 사진을 볼 수 있다. 다른 조교에게 지정된 학습상담의 사진만 뺀다(consult.can_answer 와 같은 기준)
        return query("""SELECT 1 FROM questions q WHERE q.qtype = '학습상담' AND COALESCE(q.assignee_id, 0) NOT IN (0, ?)
                        AND (q.image_id = ? OR EXISTS (SELECT 1 FROM question_images i WHERE i.question_id = q.id AND i.file_id = ?)
                             OR EXISTS (SELECT 1 FROM followups f WHERE f.question_id = q.id AND f.image_id = ?))""",
                     (g.user["id"], file_id, file_id, file_id), one=True) is None
    sid = g.user["student_id"]
    # 남의 학습질문 사진은 숨김 처리되지 않은 글의 것만
    return query("""SELECT 1 FROM materials m JOIN students s ON s.class_id = m.class_id
                    WHERE m.file_id = ? AND s.id = ? AND s.active = 1
                    UNION
                    SELECT 1 FROM questions WHERE image_id = ? AND ((qtype = '학습질문' AND hidden = 0) OR student_id = ?)
                    UNION
                    SELECT 1 FROM question_images i JOIN questions q ON q.id = i.question_id
                    WHERE i.file_id = ? AND ((q.qtype = '학습질문' AND q.hidden = 0) OR q.student_id = ?)
                    UNION
                    SELECT 1 FROM followups f JOIN questions q ON q.id = f.question_id
                    WHERE f.image_id = ? AND ((q.qtype = '학습질문' AND q.hidden = 0) OR q.student_id = ?)
""",
                 (file_id, sid, file_id, sid, file_id, sid, file_id, sid), one=True) is not None \
        or query("""SELECT 1 FROM exam_paper_files f JOIN exam_papers p ON p.id = f.paper_id
                    WHERE f.file_id = ? AND p.student_id = ?
                    UNION SELECT 1 FROM lesson_files f JOIN lessons l ON l.id = f.lesson_id JOIN students st ON st.class_id = l.class_id
                    WHERE f.file_id = ? AND st.id = ?""", (file_id, sid, file_id, sid), one=True) is not None \
        or query("""SELECT 1 FROM task_photos WHERE file_id = ? AND student_id = ?
                    UNION SELECT 1 FROM task_photo_files f JOIN task_photos p ON p.id = f.photo_id WHERE f.file_id = ? AND p.student_id = ?""",
                 (file_id, sid, file_id, sid), one=True) is not None \
        or query("""SELECT 1 FROM feedback_images i JOIN feedback_msgs m ON m.id = i.msg_id
                    JOIN feedback_threads t ON t.id = m.thread_id WHERE i.file_id = ? AND t.user_id = ?""",
                 (file_id, g.user["id"]), one=True) is not None


@bp.route("/file/<int:fid>", endpoint="file")
@login_required()
def download(fid):
    f = query("SELECT * FROM files WHERE id = ?", (fid,), one=True)
    if f is None or not _can_access_file(fid):
        abort(404)
    path = os.path.join(current_app.config["UPLOAD_DIR"], f["stored_name"])
    if not os.path.exists(path):
        abort(404)
    inline = (f["mime"].startswith("image/") or f["mime"] == "application/pdf") and request.args.get("inline") == "1"
    if not inline:
        audit("file_download", f"file:{fid}")         # 내려받을 때만 남긴다. 화면에 뜬 사진마다 쓰면 목록 한 번에 DB 쓰기가 수십 번이다
    resp = send_file(path, mimetype=f["mime"], as_attachment=not inline,
                     download_name=f["original_name"], max_age=0)
    if inline:
        # 본인 브라우저에만 두고, 볼 때마다 서버에 물어본다(로그인과 권한 검사 후 304). 로그아웃하면 다시 열리지 않는다.
        resp.headers["Cache-Control"] = "private, no-cache"
        resp.headers["X-Private-Cache"] = "1"
    else:
        resp.headers["Cache-Control"] = "no-store"
    return resp
