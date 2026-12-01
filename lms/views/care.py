"""학습 관리: 시험지 첨삭 · 수업 기록 · 취약 단원 · 학부모 리포트.

- 시험지 첨삭: 복테·모의 결과 등록 회차에서 학생이 풀이가 적힌 시험지를 사진으로 올린다 → 조교가 OMR로 틀린 문항마다
  오답 유형·메모를 단다. 학생 화면은 '시험지 제출 → 선생님 검사 → 문항별 첨삭' 세 단계로 보이고, 끝나면 알림이 간다.
- 수업 기록: 반별로 날짜·주제·수업 노트 사진을 올리면 그 반 학생 화면에 날짜순으로 쌓인다.
- 학부모 리포트: 학생마다 비밀 링크(로그인 없음). 최근 시험 득점률과 변화, 시험 결과, 단원별 성취도,
  틀린 이유(오답 분석·시험지 첨삭), 선생님 코멘트, 출결. 학부모 문자 끝에 이 링크가 붙는다."""
import json
import re
import secrets
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, make_response, redirect, render_template, request, url_for

from db import execute, query
from security import IMAGE_EXTS, audit, delete_file, save_upload, staff_required, student_required

bp = Blueprint("care", __name__)
MAX_PAPER_PHOTOS = 6
MAX_LESSON_PHOTOS = 10
ERR_TYPES = ("개념 부족", "자료 해석", "조건 독해", "계산 실수", "시간 부족", "기타")


def _photos(field, limit):
    imgs = [f for f in request.files.getlist(field) if f and f.filename]
    if len(imgs) > limit:
        raise ValueError(f"사진은 {limit}장까지 올릴 수 있어요.")
    saved = []
    try:
        for f in imgs:
            saved.append(save_upload(f, IMAGE_EXTS))
    except ValueError:
        for fid in saved:
            delete_file(fid)
        raise
    return saved


def _me():
    s = query("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id = s.class_id
                 WHERE s.id = ? AND s.active = 1""", (g.user["student_id"],), one=True)
    if s is None:
        abort(403)
    return s


def _staff_name(uid):
    u = query("SELECT role, display_name, username FROM users WHERE id = ?", (uid,), one=True) if uid else None
    if not u:
        return ""
    return "정태혁 선생님" if u["role"] == "teacher" else f"{u['display_name'] or u['username']} 조교"


# ================================================================== 시험지 첨삭
# 학생이 복테·모의 시험지(풀이 과정이 적힌 것)를 사진으로 올린다 → 조교가 OMR로 틀린 문항마다 오답 유형·메모를 단다.
@bp.app_context_processor
def _paper_counts():
    """메뉴 숫자: 강사·조교는 첨삭 기다리는 시험지 수."""
    u = g.get("user")
    if u is None or u["role"] not in ("teacher", "assistant"):
        return {}
    return {"paper_wait": query("SELECT COUNT(*) AS n FROM exam_papers WHERE status = 'submitted'", one=True)["n"]}


def paper_of(mid, student_id):
    """(시험지 행, 사진 id 목록, {문항: 첨삭})"""
    p = query("SELECT * FROM exam_papers WHERE mock_id = ? AND student_id = ?", (mid, student_id), one=True)
    if not p:
        return None, [], {}
    files = [r["file_id"] for r in query("SELECT file_id FROM exam_paper_files WHERE paper_id = ? ORDER BY pos", (p["id"],))]
    marks = {r["item_no"]: dict(r) for r in query("SELECT * FROM exam_paper_marks WHERE paper_id = ?", (p["id"],))}
    return dict(p, reviewer=_staff_name(p["reviewed_by"])), files, marks


@bp.route("/s/papers/<int:mid>")
@student_required
def s_paper_page(mid):
    """복습 테스트 첨삭: 시험지 제출과 첨삭 결과. 시험 분석 화면에 있던 칸을 1:1 관리 쪽으로 옮겼다 (2026-11-30 운영자 결정)."""
    me = _me()
    if not query("SELECT 1 FROM exam_results WHERE mock_id = ? AND student_id = ?", (mid, me["id"]), one=True):
        abort(404)
    mock = query("SELECT m.id, m.round_no, b.title AS book_title, b.kind FROM mocks m JOIN books b ON b.id = m.book_id WHERE m.id = ?", (mid,), one=True)
    paper, files, marks = paper_of(mid, me["id"])
    if mock is None or (mock["kind"] != "복습 테스트" and not paper):
        abort(404)
    return render_template("student/paper.html", mock=mock, paper=paper, paper_files=files, paper_marks=marks)


@bp.route("/s/analysis/<int:mid>/paper", methods=["POST"])
@student_required
def s_paper(mid):
    """내 결과 등록 회차에만 올릴 수 있다. 첨삭 전에는 다시 올리면 사진이 바뀐다."""
    me = _me()
    if not query("SELECT 1 FROM exam_results WHERE mock_id = ? AND student_id = ?", (mid, me["id"]), one=True):
        abort(404)
    p = query("SELECT * FROM exam_papers WHERE mock_id = ? AND student_id = ?", (mid, me["id"]), one=True)
    back = url_for("care.s_paper_page", mid=mid)
    kind = query("SELECT b.kind FROM mocks m JOIN books b ON b.id = m.book_id WHERE m.id = ?", (mid,), one=True)
    if not p and (not kind or kind["kind"] != "복습 테스트"):        # 시험지 첨삭은 복습 테스트만 (모의고사는 1:1 피드백)
        flash("모의고사는 Full 모의고사 피드백으로 요청해 주세요.", "error")
        return redirect(url_for("books.analysis_home", mock=mid) + "#feedback")
    if p and p["status"] == "done":
        flash("첨삭이 끝난 시험지는 다시 올릴 수 없어요.", "error")
        return redirect(back)
    try:
        photos = _photos("image", MAX_PAPER_PHOTOS)
        if not photos:
            raise ValueError("시험지 사진을 1장 이상 올려 주세요.")
    except ValueError as e:
        flash(str(e), "error")
        return redirect(back)
    note = request.form.get("note", "").strip()[:1000]
    if p:
        old = [r["file_id"] for r in query("SELECT file_id FROM exam_paper_files WHERE paper_id = ?", (p["id"],))]
        execute("DELETE FROM exam_paper_files WHERE paper_id = ?", (p["id"],))
        for fid in old:
            delete_file(fid)
        execute("UPDATE exam_papers SET note = ?, submitted_at = datetime('now', 'localtime') WHERE id = ?", (note, p["id"]))
        pid = p["id"]
    else:
        pid = execute("INSERT INTO exam_papers (mock_id, student_id, note) VALUES (?, ?, ?)", (mid, me["id"], note))
    for pos, fid in enumerate(photos, start=1):
        execute("INSERT INTO exam_paper_files (paper_id, file_id, pos) VALUES (?, ?, ?)", (pid, fid, pos))
    audit("paper_submit", f"mock:{mid}")
    flash("시험지를 제출했어요.", "ok")
    return redirect(back)


@bp.route("/t/papers")
@staff_required
def t_papers():
    status = "done" if request.args.get("status") == "done" else "submitted"
    rows = query(f"""SELECT p.*, st.name, st.student_no, c.name AS cls, b.title AS book_title, m.round_no, r.score, m.full_score,
                            (SELECT COUNT(*) FROM exam_paper_files f WHERE f.paper_id = p.id) AS n_files
                     FROM exam_papers p JOIN students st ON st.id = p.student_id JOIN classes c ON c.id = st.class_id
                     JOIN mocks m ON m.id = p.mock_id JOIN books b ON b.id = m.book_id
                     LEFT JOIN exam_results r ON r.mock_id = p.mock_id AND r.student_id = p.student_id
                     WHERE p.status = ? ORDER BY p.submitted_at {'ASC' if status == 'submitted' else 'DESC'} LIMIT 300""", (status,))
    counts = {r["status"]: r["n"] for r in query("SELECT status, COUNT(*) AS n FROM exam_papers GROUP BY status")}
    import analysis
    return render_template("care/t_papers.html", rows=rows, status=status, counts=counts, fmt=analysis._fmt)


@bp.route("/t/papers/<int:pid>", methods=["GET", "POST"])
@staff_required
def t_paper(pid):
    import exams
    p = query("""SELECT p.*, st.name, st.student_no, c.name AS cls FROM exam_papers p
                 JOIN students st ON st.id = p.student_id JOIN classes c ON c.id = st.class_id WHERE p.id = ?""", (pid,), one=True) or abort(404)
    rep = exams.student_report(p["mock_id"], p["student_id"])
    if rep is None:
        abort(404)
    n = rep["mock"]["n_items"]
    if request.method == "POST":
        execute("DELETE FROM exam_paper_marks WHERE paper_id = ?", (pid,))
        for i in range(1, n + 1):
            reason = request.form.get(f"r{i}", "")
            reason = reason if reason in ERR_TYPES else ""
            memo = request.form.get(f"m{i}", "").strip()[:500]
            if reason or memo:
                execute("INSERT INTO exam_paper_marks (paper_id, item_no, reason, memo) VALUES (?, ?, ?, ?)", (pid, i, reason, memo))
        execute("""UPDATE exam_papers SET status = 'done', comment = ?, reviewed_by = ?, reviewed_at = datetime('now', 'localtime')
                   WHERE id = ?""", (request.form.get("comment", "").strip()[:1500], g.user["id"], pid))
        audit("paper_review", f"paper:{pid}")
        from views.pwa import notify_student
        notify_student(p["student_id"], "복습 테스트 첨삭 완료", exams.exam_title(rep["mock"]),
                       url_for("care.s_paper_page", mid=p["mock_id"]))
        flash(f"{p['name']} 학생 복습 테스트 첨삭을 저장했어요.", "ok")
        return redirect(url_for("care.t_paper", pid=pid))        # 등록은 등록만. 이전, 다음, 닫기는 따로 누른다
    _, files, marks = paper_of(p["mock_id"], p["student_id"])
    fb = query("""SELECT t.id, t.status FROM feedback_threads t JOIN users u ON u.id = t.user_id
                  WHERE t.mock_id = ? AND u.student_id = ?""", (p["mock_id"], p["student_id"]), one=True)
    from views.teacher import queue_around
    prev_id, next_id = queue_around([r["id"] for r in query("SELECT id FROM exam_papers WHERE status = 'submitted' ORDER BY submitted_at, id")], pid)
    return render_template("care/t_paper.html", prev_id=prev_id, next_id=next_id, fb=fb, p=p, rep=rep, files=files, marks=marks, err_types=ERR_TYPES,
                           title=exams.exam_title(rep["mock"]), reviewer=_staff_name(p["reviewed_by"]), pct1=exams.pct1)


def paper_review_counts(month):
    """{조교 id: 그 달 시험지 첨삭 건수} — 월급 산정 표에 쓴다."""
    return {r["u"]: r["n"] for r in query("""SELECT reviewed_by AS u, COUNT(*) AS n FROM exam_papers
                                             WHERE status = 'done' AND strftime('%Y-%m', reviewed_at) = ? GROUP BY reviewed_by""", (month,))}


# ================================================================== 수업 기록
@bp.route("/s/lessons")
@student_required
def s_lessons():
    me = _me()
    rows = [dict(r, files=[x["file_id"] for x in query("SELECT file_id FROM lesson_files WHERE lesson_id = ? ORDER BY pos", (r["id"],))])
            for r in query("SELECT * FROM lessons WHERE class_id = ? ORDER BY day DESC, id DESC LIMIT 60", (me["class_id"],))]
    week_ago = (date.today() - timedelta(days=3)).isoformat()
    # 그 수업 날부터 6일 안에 올라온 강의 영상 (결석생이 놓친 주차 영상을 바로 찾게)
    vids = query("""SELECT id, title, url, created_at FROM videos WHERE class_id = ?
                    AND (expires_on IS NULL OR expires_on = '' OR expires_on >= date('now', 'localtime'))""", (me["class_id"],))
    for r in rows:
        end = (date.fromisoformat(r["day"]) + timedelta(days=6)).isoformat()
        r["videos"] = [v for v in vids if r["day"] <= v["created_at"][:10] <= end]
    # 한 번에 하나만 펼친다 (고르지 않았으면 가장 최근). 노트 사진이 주차마다 쌓여 화면이 끝없이 길어지지 않게.
    pick = request.args.get("l", type=int)
    if not any(r["id"] == pick for r in rows):
        pick = rows[0]["id"] if rows else None
    return render_template("care/s_lessons.html", me=me, rows=[r for r in rows if r["id"] == pick],
                           others=[r for r in rows if r["id"] != pick], new_since=week_ago)


@bp.route("/t/lessons/<int:lid>")
@staff_required
def t_lesson(lid):
    """올린 수업 기록 한 건 (목록의 주제에서 온다)."""
    l = query("SELECT l.*, c.name AS cls FROM lessons l JOIN classes c ON c.id = l.class_id WHERE l.id = ?", (lid,), one=True)
    if l is None:
        abort(404)
    files = [x["file_id"] for x in query("SELECT file_id FROM lesson_files WHERE lesson_id = ? ORDER BY pos", (lid,))]
    return render_template("care/t_lesson.html", l=l, files=files)


@bp.route("/t/lessons", methods=["GET", "POST"])
@staff_required
def t_lessons():
    if request.method == "POST":
        cid = request.form.get("class_id", type=int)
        sess = request.form.get("session", type=int)          # 수업 일정의 수업 칸에서 올렸으면 그 칸으로 돌아간다

        def back(**kw):
            return redirect(url_for("schedule.session", sid=sess) + "#lesson" if sess else url_for("care.t_lessons", **kw))
        title = request.form.get("title", "").strip()[:120]
        day = request.form.get("day", "") or date.today().isoformat()
        try:
            date.fromisoformat(day)
        except ValueError:
            day = date.today().isoformat()
        if not cid or not title or not query("SELECT 1 FROM classes WHERE id = ?", (cid,), one=True):
            flash("반과 주제를 입력해 주세요.", "error")
            return back()
        try:
            photos = _photos("image", MAX_LESSON_PHOTOS)
        except ValueError as e:
            flash(str(e), "error")
            return back()
        if not photos and not request.form.get("body", "").strip():       # 빈 기록이 '0장'으로 쌓이지 않게
            flash("노트 사진 또는 한 줄 정리를 입력해 주세요.", "error")
            return back(c=cid)
        lid = execute("INSERT INTO lessons (class_id, day, title, body, created_by) VALUES (?, ?, ?, ?, ?)",
                      (cid, day, title, request.form.get("body", "").strip()[:2000], g.user["id"]))
        for pos, fid in enumerate(photos, start=1):
            execute("INSERT INTO lesson_files (lesson_id, file_id, pos) VALUES (?, ?, ?)", (lid, fid, pos))
        audit("lesson_create", f"lesson:{lid}")
        from views.pwa import notify_users
        uids = [r["id"] for r in query("SELECT u.id FROM users u JOIN students s ON s.id = u.student_id WHERE s.class_id = ? AND s.active = 1", (cid,))]
        if uids:
            notify_users(uids, "수업 기록", f"{title}, 노트 {len(photos)}장" if photos else title, url_for("care.s_lessons"))
        flash("수업 기록을 등록했어요.", "ok")
        return back(c=cid)
    cid = request.args.get("c", type=int)
    n = max(20, min(request.args.get("n", 20, type=int), 1000))
    where, args = ("WHERE l.class_id = ?", (cid,)) if cid else ("", ())
    total = query(f"SELECT COUNT(*) AS n FROM lessons l {where}", args, one=True)["n"]
    rows = query(f"""SELECT l.*, c.name AS cls, (SELECT COUNT(*) FROM lesson_files f WHERE f.lesson_id = l.id) AS n_files
                     FROM lessons l JOIN classes c ON c.id = l.class_id {where} ORDER BY l.day DESC, l.id DESC LIMIT ?""", args + (n,))
    classes = query("SELECT id, name FROM classes WHERE archived = 0 ORDER BY is_test, name")
    return render_template("care/t_lessons.html", rows=rows, classes=classes, today=date.today().isoformat(),
                           last_cid=cid, total=total, n=n)      # 방금 올린 반을 그대로 골라 둔다 (목록도 그 반만)


@bp.route("/t/lessons/<int:lid>/delete", methods=["POST"])
@staff_required
def t_lesson_delete(lid):
    for r in query("SELECT file_id FROM lesson_files WHERE lesson_id = ?", (lid,)):
        delete_file(r["file_id"])
    execute("DELETE FROM lessons WHERE id = ?", (lid,))
    flash("수업 기록을 삭제했어요.", "ok")
    return redirect(url_for("care.t_lessons"))


# ================================================================== 취약 단원
def unit_scores(student_id, limit=6, kind=None):
    """최근 복테·모의(문항정보에 단원이 있는 시험)에서 단원별 값. [{unit, got, total, pct, label}] 낮은 순.
    복습 테스트는 문항 수 기준(맞힌 문항/문항), 모의고사는 득점 기준(득점/배점) (2026-11-30 운영자 결정).
    kind 를 주면 그 종류의 시험만 본다. 안 주면 둘을 섞어 비율만 쓴다(약한 단원 고르기)."""
    import exams
    tot, got = {}, {}
    rows = query("""SELECT r.mock_id FROM exam_results r JOIN mocks m ON m.id = r.mock_id JOIN books b ON b.id = m.book_id
                    WHERE r.student_id = ? AND m.n_items > 0 AND b.is_practice = 0 AND (? IS NULL OR b.kind = ?)
                    ORDER BY m.exam_date DESC, r.updated_at DESC LIMIT ?""", (student_id, kind, kind, limit))
    for r in rows:
        rep = exams.student_report(r["mock_id"], student_id)
        if not rep:
            continue
        m = rep["mock"]
        by_item = m.get("kind") == "복습 테스트"
        for i, p in enumerate(m["pts"]):
            u = (m["info"].get(i + 1, {}) or {}).get("unit")
            if not u:
                continue
            w = 1 if by_item else p
            tot[u] = tot.get(u, 0) + w
            got[u] = got.get(u, 0) + (0 if (i + 1) in rep["wrong"] else w)
    label = "문항" if kind == "복습 테스트" else "점"
    num = lambda v: int(v) if float(v).is_integer() else round(v, 1)
    out = [{"unit": u, "got": num(got[u]), "total": num(tot[u]), "pct": round(100 * got[u] / tot[u]) if tot[u] else 0, "label": label} for u in tot]
    return sorted(out, key=lambda x: (x["pct"], -x["total"]))


def topic_for_unit(unit):
    """단원 이름과 통과 Quiz TOPIC 제목이 겹치면 그 TOPIC."""
    import quiz_topics
    u = (unit or "").replace(" ", "")
    for t in quiz_topics.TOPICS:
        tt = t["title"].replace(" ", "")
        if tt and (tt in u or u in tt):
            return t
    return None


def weak_card(student_id, kind=None):
    us = unit_scores(student_id, kind=kind)
    weak = next((u for u in us if u["total"] >= 2 and u["pct"] < 80), None)   # 두 문항(또는 2점) 이상 나온 단원만
    if not weak:
        return us, None
    import exams
    wrongs = []
    # 위 막대(unit_scores)와 같은 최근 6회만 본다 (전체 회차를 세면 "0/7.5점"과 문항 수가 어긋난다)
    for r in query("""SELECT r.mock_id FROM exam_results r JOIN mocks m ON m.id = r.mock_id JOIN books b ON b.id = m.book_id
                      WHERE r.student_id = ? AND m.n_items > 0 AND b.is_practice = 0 AND (? IS NULL OR b.kind = ?)
                      ORDER BY m.exam_date DESC, r.updated_at DESC LIMIT 6""", (student_id, kind, kind)):
        rep = exams.student_report(r["mock_id"], student_id)
        if rep:
            wrongs += [(exams.exam_title(rep["mock"]), a["no"]) for a in rep["wrongs"] if a["unit"] == weak["unit"]]
    return us, {"unit": weak, "wrongs": wrongs, "topic": topic_for_unit(weak["unit"])}


# ================================================================== 학부모 리포트
def parent_token(student_id, renew=False):
    s = query("SELECT parent_token FROM students WHERE id = ?", (student_id,), one=True)
    if s and s["parent_token"] and not renew:
        return s["parent_token"]
    tok = secrets.token_urlsafe(18)
    execute("UPDATE students SET parent_token = ? WHERE id = ?", (tok, student_id))
    return tok


def parent_report(student_id, limit=6):
    import exams
    import sysdata
    s = query("SELECT s.*, c.name AS cls FROM students s JOIN classes c ON c.id = s.class_id WHERE s.id = ?", (student_id,), one=True)
    rows = query("""SELECT r.mock_id FROM exam_results r JOIN mocks m ON m.id = r.mock_id JOIN books b ON b.id = m.book_id
                    WHERE r.student_id = ? AND m.n_items > 0 AND b.is_practice = 0
                    ORDER BY m.exam_date DESC, r.updated_at DESC LIMIT ?""", (student_id, limit))
    exams_out = []
    for r in rows:
        cs = exams.class_stats(r["mock_id"])
        rep = exams.student_report(r["mock_id"], student_id, cs)
        if not rep:
            continue
        import analysis
        cuts = analysis.grade_cuts([x["score"] for x in cs["rows"]]) if rep["mock"].get("kind") == "모의고사" else []
        _, _, marks = paper_of(r["mock_id"], student_id)
        whys = []
        # 문항별 오답 사유: 이 학생이 오답 체크에서 고른 것, 이 문항을 틀린 다른 수강생들이 많이 고른 것(최대 3개)
        from collections import Counter
        from views.study import WRONG_REASONS
        short = {key: name for key, _, name, _ in WRONG_REASONS}
        mine_why, others, others_n = {}, {}, Counter()
        for n in query("""SELECT w.item_no, w.reasons, u.student_id FROM wrong_notes w JOIN users u ON u.id = w.user_id
                           WHERE w.mock_id = ? AND w.reasons != ''""", (r["mock_id"],)):
            keys = [x for x in n["reasons"].split(",") if x in short]
            if n["student_id"] == student_id:
                mine_why[n["item_no"]] = [short[x] for x in keys]
            else:
                others.setdefault(n["item_no"], Counter()).update(keys)
                others_n[n["item_no"]] += 1
        for a in rep["wrongs"]:
            k = marks.get(a["no"], {})
            # 번호·유형은 앞에 따로 나오니 분석 문장의 '4번은 ○○ 오류입니다(…)' 머리는 떼고 고른 선지 설명만 남긴다
            text = k.get("memo") or re.sub(r"^\d+번은 (?:\S+ )*?오류(?:입니다|로,)\s*\(?", "", a["analysis"] or "").rstrip(").")
            whys.append({"no": a["no"], "type": a["type"], "text": "" if text == f"{a['no']}번" or text.endswith("분류한 문항입니다") else text,
                         "unit": a.get("unit") or "", "mine": a.get("mine") or "", "key": a.get("key") or "",
                         "picked": mine_why.get(a["no"], []), "rate": a.get("rate_all"),
                         "common": [short[x] for x, _ in others.get(a["no"], Counter()).most_common(3)], "common_n": others_n[a["no"]]})
        full = rep["mock"]["full_score"]
        exams_out.append({"mock_id": r["mock_id"], "title": exams.exam_title(rep["mock"]), "kind": rep["mock"].get("kind") or "", "score": rep["r"]["score"], "full": full, "avg": rep["st"]["avg"], "all_avg": rep["all"]["avg"],
                          "date": rep["mock"]["exam_date"], "rate": round(100 * rep["r"]["score"] / full) if full else None,
                          "n_wrong": len(rep["wrong"]), "wrong_nos": list(rep["wrong"]), "n": rep["mock"]["n_items"], "whys": whys,
                          "all_avg": rep["all"]["avg"], "cuts": [c["raw"] for c in cuts[:3]],
                          "grade": analysis.grade_for(rep["r"]["score"], cuts)})
    last = exams_out[0] if exams_out else None
    prev = next((e for e in exams_out[1:] if e["kind"] == last["kind"]), None) if last else None   # 같은 종류끼리 비교
    delta = (last["rate"] - prev["rate"]) if last and prev and last["rate"] is not None and prev["rate"] is not None else None
    comment = query("""SELECT x.text, x.at, x.src, x.mock_id FROM (
                         SELECT comment AS text, reviewed_at AS at, '복습 테스트 첨삭 코멘트' AS src, mock_id FROM exam_papers
                          WHERE student_id = ? AND comment != ''
                         UNION ALL SELECT ta_note, ta_at, '회차 화면의 학생 메모', mock_id FROM exam_results
                          WHERE student_id = ? AND ta_note != '') x
                       ORDER BY x.at DESC LIMIT 1""", (student_id, student_id), one=True)
    units, weak = weak_card(student_id)
    att = sysdata.attendance(sysdata.code_of_student(student_id))
    lines = []                                                 # 요약: 숫자로만
    if last:
        v, top, unit = score_parts(last)
        lines.append(f"{last['title']} {num_fmt(v)}/{num_fmt(top)}{unit}, 반 평균 {last['avg']}점이에요.")
    if weak:
        low = [u["unit"] for u in units[:6] if u["pct"] == weak["unit"]["pct"]] or [weak["unit"]["unit"]]   # 아래 막대에 보이는 단원 중 같은 값은 모두
        lines.append(f"최근 시험에서 가장 많이 틀린 단원: {', '.join(low)} (정답률 {weak['unit']['pct']}%)")
    # 이번 주차 상세 피드백: 가장 최근 시험과 같은 주차(진도 일정표)에 본 시험들
    # 주차별 상세 피드백: 같은 주차(진도 일정표)에 본 시험끼리 묶는다. 최근 주차가 먼저, 주차 안에서는 복습 테스트가 먼저
    weeks = {}
    for e in exams_out:
        no = exams.week_tests(e["mock_id"], student_id)[0]
        w = weeks.setdefault(str(no) if no else f"m{e['mock_id']}", {"no": no, "name": f"{no}주차" if no else e["title"], "exams": []})
        w["exams"].append(e)
    for key, w in weeks.items():
        w["key"] = key
        w["exams"].sort(key=lambda e: e["kind"] != "복습 테스트")
    units_by = {k: unit_scores(student_id, kind=k)[:6] for k in ("복습 테스트", "모의고사")}   # 화면에는 시험 종류마다 따로
    return {"s": s, "exams": exams_out, "last": last, "delta": delta, "comment": comment, "units": units[:6], "units_by": units_by, "weak": weak,
            "att": att, "lines": lines, "weeks": list(weeks.values())}


def num_fmt(x):
    import analysis
    return analysis._fmt(x)


def score_parts(e):
    """그 시험을 적는 법: 복습 테스트는 (맞힌 문항 수, 전체 문항 수, '문항'), 그 밖에는 (득점, 만점, '점')."""
    items = e.get("n_items") or (e.get("n") if "n_wrong" in e and "n_items" not in e else None)
    if e.get("kind") == "복습 테스트" and items:
        return items - e.get("n_wrong", 0), items, "문항"
    return e["score"], e["full"], "점"


def rate_chart(exams_out):
    """점수 꺾은선 (오래된 것부터). 세로축은 환산하지 않은 실제 값: 복습 테스트는 맞힌 문항 수, 모의고사는 점수. 반 평균 점선, 점마다 말풍선."""
    seq = [e for e in reversed(exams_out) if e["rate"] is not None]
    W, H, L, R, T, B = 640, 250, 46, 18, 26, 44
    if not seq:
        return {"pts": []}
    parts = [score_parts(e) for e in seq]
    unit = parts[0][2] if len({u for _, _, u in parts}) == 1 else "점"
    if unit == "점":
        parts = [(e["score"], e["full"], "점") for e in seq]
    vmax = max(t for _, t, _ in parts) or 1
    pw, ph = W - L - R, H - T - B
    x = lambda i: L + pw * (i + 0.5) / len(seq)
    y = lambda v: T + ph * (1 - min(v, vmax) / vmax)
    pts = []
    mixed = len({e.get("kind") for e in seq}) > 1               # 학부모 리포트처럼 복테와 모의고사가 섞이면 종류를 붙인다
    for i, e in enumerate(seq):
        v, top, _ = parts[i]
        avg = e.get("all_avg", e.get("avg"))                     # 점선은 전체 수강생 평균 (2026-12-02 운영자 결정). 없으면 반 평균
        if avg is not None and unit == "문항" and e["full"]:
            avg = round(avg * top / e["full"], 1)                # 평균 점수를 문항 수로 (복습 테스트는 문항마다 배점이 같다)
        m = re.search(r"(\d+)회", e["title"] or "")
        tx = min(max(x(i), L + 120), W - R - 120)               # 말풍선이 그림 밖으로 나가지 않게
        pts.append({"x": round(x(i), 1), "y": round(y(v), 1), "v": v, "avg": avg, "ay": round(y(avg), 1) if avg is not None else None,
                    "lab": (("복테 " if e.get("kind") == "복습 테스트" else "모의 ") if mixed else "") + (f"{m.group(1)}회" if m else str(i + 1)), "title": e["title"], "date": (e["date"] or ""),
                    "score": e["score"], "full": e["full"], "avg_score": e.get("avg"), "tx": round(tx, 1),
                    "tip": f"{num_fmt(v)}/{num_fmt(top)}{unit}", "avg_tip": f"전체 수강생 평균 {num_fmt(avg)}{unit}" if avg is not None else "",
                    "ty": round(y(v) - 64 if y(v) - 64 > 2 else y(v) + 14, 1)})
    step = vmax / 5
    return {"w": W, "h": H, "l": L, "r": W - R, "t": T, "b": H - B, "pts": pts, "unit": unit, "name": "정답 문항" if unit == "문항" else "점수",
            "poly": " ".join(f"{p['x']},{p['y']}" for p in pts),
            "avg_poly": " ".join(f"{p['x']},{p['ay']}" for p in pts if p["ay"] is not None),
            "yticks": [{"v": k, "lab": num_fmt(round(step * k, 1)), "y": round(y(step * k), 1)} for k in range(6)],
            "every": max(1, -(-len(pts) // 10))}                # 가로축 글자가 겹치지 않게 (점 10개 넘으면 건너뛰기)


def kind_view(exams_out, kind, n=6):
    """한 종류(복습 테스트 / 모의고사)만: 최근 n회, 맨 위 회차, 직전 같은 종류 대비 변화, 득점률 그래프."""
    ex = [e for e in exams_out if e["kind"] == kind][:n]
    last = ex[0] if ex else None
    prev = ex[1] if len(ex) > 1 else None
    delta = (last["rate"] - prev["rate"]) if last and prev and last["rate"] is not None and prev["rate"] is not None else None
    change = None                                              # 직전 회차와 견주는 글은 적지 않는다 (2026-11-30 운영자 지시)
    return {"exams": ex, "last": last, "delta": delta, "change": change, "chart": rate_chart(ex), "lines": []}


@bp.route("/p/<token>")
def parent_page(token):
    """학부모 리포트 (로그인 없음, 비밀 링크). 검색 엔진에는 나오지 않는다(noindex)."""
    if len(token) < 16:
        abort(404)
    s = query("SELECT id FROM students WHERE parent_token = ? AND active = 1", (token,), one=True) or abort(404)
    rep = parent_report(s["id"], limit=12)
    import analysis
    kind = analysis.kind_arg(request.args.get("kind"), rep["last"]["kind"] if rep["last"] else "복습 테스트")
    kv = kind_view(rep["exams"], kind)
    kv["lines"] += [ln for ln in rep["lines"] if ln.startswith("최근 시험에서")]      # 요약도 그 종류만 (약한 단원 줄은 공통)
    counts = {k: sum(1 for e in rep["exams"] if e["kind"] == k) for k in analysis.KIND_KEYS.values()}
    week = next((w for w in rep["weeks"] if w["key"] == request.args.get("w")), rep["weeks"][0] if rep["weeks"] else None)
    resp = make_response(render_template("care/parent.html", r=rep, k=kv, week=week, kind=kind, kind_counts=counts, token=token, chart=kv["chart"], fmt=num_fmt))
    # 로그인 없는 화면이라 app.py 의 no-store 가 붙지 않는다. 성적·출결이 브라우저·프록시에 남지 않게 한다
    resp.headers["Cache-Control"] = "no-store"
    return resp


@bp.route("/t/students/<int:sid>/parent-link", methods=["POST"])
@staff_required
def t_parent_link(sid):
    if not query("SELECT 1 FROM students WHERE id = ?", (sid,), one=True):
        abort(404)
    parent_token(sid, renew=request.form.get("renew") == "1")
    audit("parent_link", f"student:{sid}")
    flash("학부모 리포트 링크를 새로 만들었어요. 이전 링크는 이제 열리지 않아요." if request.form.get("renew") == "1" else "학부모 리포트 링크를 만들었어요.", "ok")
    return redirect(url_for("teacher.student_detail", sid=sid) + "#parent")
