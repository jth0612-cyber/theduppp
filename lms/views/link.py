"""조교 시스템 ↔ 웹 연동 화면과 주소.

- /api/sync        시트(Apps Script)가 앱용 표를 보내는 곳. 키(Bearer 토큰)가 맞아야 받는다.
- /api/sync/redo   학생이 웹에서 고른 '다시 풀기' 결과를 시트가 가져가는 곳.
- /t/link          강사·조교: 연동 상태, 연동 키 발급, CSV 직접 올리기, 시트에 붙일 코드.
- /s/link          가입 전부터 있던 학생 계정을 학생코드와 잇기.
- /s/attendance    내 출결.
"""
from datetime import date

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

import sysdata
from db import execute, normalize_student_code, query
from security import IMAGE_EXTS, audit, delete_file, save_upload, staff_required, student_required, teacher_required

api = Blueprint("link_api", __name__)
bp = Blueprint("link", __name__)

MAX_ROWS = 60000           # 한 번에 받는 줄 수 (반 2개 × 100명 × 한 해치 기록이면 충분)


@api.route("/api/sync", methods=["POST"])
def sync():
    if not sysdata.token_ok(request.headers.get("Authorization")):
        return jsonify(ok=False, error="키(토큰)가 일치하지 않아요."), 401
    body = request.get_json(silent=True) or {}
    tables = body.get("tables")
    if not isinstance(tables, dict) or not tables:
        return jsonify(ok=False, error="tables 가 비어 있어요."), 400
    if sum(len(v) for v in tables.values() if isinstance(v, list)) > MAX_ROWS:
        return jsonify(ok=False, error="한 번에 보내는 줄이 너무 많아요. 표를 나눠 보내 주세요."), 413
    done, unknown, codes = sysdata.store(tables, "시트 자동 연동")
    if "출결" in done:                                   # 출결은 수업 일정의 수업 칸 출석으로도 채운다
        from views.schedule import sync_sys_attendance
        sync_sys_attendance()
    audit("sys_sync", ",".join(f"{k}:{v}" for k, v in done.items()), username="sheet")
    return jsonify(ok=True, saved=done, unknown=unknown, codes=codes, at=sysdata.now_kst())


@api.route("/api/sync/redo")
def sync_redo():
    if not sysdata.token_ok(request.headers.get("Authorization")):
        return jsonify(ok=False, error="키(토큰)가 일치하지 않아요."), 401
    rows = [["학생코드", "시험명", "문항번호", "다시풀기", "기록시각"]] + \
           [[r["code"], r["exam"], r["item_no"], r["result"], r["at"]] for r in query("SELECT * FROM sys_redo ORDER BY at")]
    return jsonify(ok=True, rows=rows)


# ---------------------------------------------------------------- 강사·조교 화면
def _page(**extra):
    linked = query("""SELECT COUNT(DISTINCT sc.code) AS n FROM student_codes sc JOIN sys_rows r ON r.code = sc.code
                      WHERE sc.student_id IS NOT NULL""", one=True)["n"]
    with_data = query("SELECT COUNT(DISTINCT code) AS n FROM sys_rows WHERE tbl != '코드'", one=True)["n"]
    return render_template("teacher/link.html", tables=sysdata.synced_summary(), token_at=sysdata.token_info(),
                           linked=linked, with_data=with_data, base=request.url_root.rstrip("/"),
                           redo_n=query("SELECT COUNT(*) AS n FROM sys_redo", one=True)["n"], **extra)


@bp.route("/t/link")
@staff_required
def t_link():
    return _page()


@bp.route("/t/link/token", methods=["POST"])
@teacher_required      # 새 키를 만들면 시트 연동이 끊기고, 키를 쥔 사람은 성적과 출결을 덮어쓸 수 있다 (운영자 결정 2026-12-08)
def t_link_token():
    token = sysdata.new_token()
    audit("sys_token_new")
    flash("새 키를 만들었어요. 이 화면을 벗어나면 다시 볼 수 없으니 지금 시트에 붙여 넣어 주세요. 이전 키는 이제 쓸 수 없어요.", "ok")
    return _page(new_token=token)


@bp.route("/t/link/upload", methods=["POST"])
@staff_required
def t_link_upload():
    files = [f for f in request.files.getlist("files") if f and f.filename]
    if not files:
        flash("올릴 CSV 파일을 선택해 주세요.", "error")
        return redirect(url_for("link.t_link"))
    tables, skipped = {}, []
    for f in files:
        try:
            grid = sysdata.parse_csv(f.read())
        except ValueError as e:
            skipped.append(f"{f.filename}: {e}")
            continue
        if not grid:
            skipped.append(f"{f.filename}: 빈 파일")
            continue
        key = sysdata.table_key(f.filename) or sysdata.guess_table([h.strip() for h in grid[0]])
        if key is None:
            skipped.append(f"{f.filename}: 어떤 표인지 알 수 없어요 (파일 이름이나 머리글을 확인해 주세요)")
            continue
        tables[key] = grid
    done, _, codes = sysdata.store(tables, f"CSV 직접 올림 ({g.user['username']})")
    if "출결" in done:                                   # 출결은 수업 일정의 수업 칸 출석으로도 채운다
        from views.schedule import sync_sys_attendance
        sync_sys_attendance()
    audit("sys_upload", ",".join(f"{k}:{v}" for k, v in done.items()))
    if done:
        flash("반영했어요: " + ", ".join(f"{k} {v}줄" for k, v in done.items()), "ok")
    if codes and codes["no_class"]:
        flash("웹에 없는 반 이름이라 가입 코드로 넣지 못했어요: " + ", ".join(codes["no_class"]) + ". 반 이름을 시트와 똑같이 맞춰 주세요.", "error")
    for s in skipped:
        flash(s, "error")
    return redirect(url_for("link.t_link"))


# ---------------------------------------------------------------- 학생
@bp.route("/s/link", methods=["POST"])
@student_required
def s_link():
    """이미 가입한 학생이 학생코드를 넣어 시스템 기록과 잇는다 (코드는 한 사람만 쓸 수 있다)."""
    sid = g.user["student_id"]
    if sysdata.code_of_student(sid):
        flash("이미 학생코드가 연결돼 있어요.", "ok")
        return redirect(request.referrer or url_for("student.scores"))
    code = normalize_student_code(request.form.get("code", ""))
    me = query("SELECT class_id FROM students WHERE id = ?", (sid,), one=True)
    sc = query("SELECT * FROM student_codes WHERE code = ?", (code,), one=True) if code else None
    if sc is None or sc["student_id"]:
        audit("sys_link_failed", f"code:{code[:4]}")
        flash("학생코드가 맞지 않거나 이미 사용된 코드예요. 조교 선생님에게 확인해 주세요.", "error")
    elif sc["class_id"] != me["class_id"]:
        flash("다른 반의 학생코드예요. 조교 선생님에게 확인해 주세요.", "error")
    else:
        execute("UPDATE student_codes SET student_id = ?, used_at = datetime('now', 'localtime') WHERE id = ?", (sid, sc["id"]))
        audit("sys_link", f"student:{sid}")
        flash("학생코드를 연결했어요.", "ok")
    return redirect(request.referrer or url_for("student.scores"))


@bp.route("/s/redo", methods=["POST"])
@student_required
def s_redo():
    code = sysdata.code_of_student(g.user["student_id"])
    exam, no, result = request.form.get("exam", ""), request.form.get("no", type=int), request.form.get("result", "")
    if not code or result not in ("맞힘", "또 틀림", "") or not no:
        abort(400)
    if not any(i["no"] == no for gr in sysdata.wrong_notes(code) if gr["exam"] == exam for i in gr["items"]):
        abort(404)
    if result:
        execute("""INSERT INTO sys_redo (code, exam, item_no, result, at) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(code, exam, item_no) DO UPDATE SET result = excluded.result, at = excluded.at""",
                (code, exam, no, result, sysdata.now_kst()))
    else:
        execute("DELETE FROM sys_redo WHERE code = ? AND exam = ? AND item_no = ?", (code, exam, no))
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True)
    return redirect(url_for("study.wrong_notes") + "#sys")


@bp.route("/s/tasks")
@student_required
def s_tasks():
    """과제 (조교 시스템 '과제' 표): 날짜·교재·범위·제출·맞은 수."""
    code = sysdata.code_of_student(g.user["student_id"])
    rows = sysdata.tasks(code)
    photos = {r["tkey"]: r for r in query("SELECT * FROM task_photos WHERE student_id = ?", (g.user["student_id"],))}
    more = _more_files([p["id"] for p in photos.values()])
    for r in rows:
        p = photos.get(r["key"])
        r["photo"] = dict(p, files=[p["file_id"]] + more.get(p["id"], [])) if p else None
        if p and p["checked_at"] and r["submit"] not in ("O", "o", "제출", "완료", "1"):
            r["submit"] = "제출"                            # 강사나 조교가 확인 완료를 누르면 제출한 과제다 (2026-11-30 운영자 결정)
    left = [r for r in rows if r["submit"] not in ("O", "o", "제출", "완료", "1")]
    left = [r for r in left if not r["photo"] or r["photo"]["rejected_at"]]   # 사진을 낸 과제는 확인 대기로 센다 (다시 제출 요청을 받은 것은 미제출)
    return render_template("student/tasks.html", code=code, rows=rows, left=len(left), today=date.today().isoformat())   # 기한이 지난 '안 냄'만 빨강


# ---------- 과제 OMR 사진 제출: 수업에 와서 내도 되고 찍어서 올려도 된다 (2026-11-30 운영자 결정) ----------
MAX_TASK_PHOTOS = 6


def _more_files(photo_ids):
    """{사진 묶음 id: [둘째 장부터의 파일 id]}"""
    out = {}
    if photo_ids:
        marks = ",".join("?" * len(photo_ids))
        for r in query(f"SELECT photo_id, file_id FROM task_photo_files WHERE photo_id IN ({marks}) ORDER BY pos, id", photo_ids):
            out.setdefault(r["photo_id"], []).append(r["file_id"])
    return out


@bp.app_context_processor
def _task_counts():
    u = g.get("user")
    if u is None or u["role"] not in ("teacher", "assistant"):
        return {}
    return {"task_wait": query("SELECT COUNT(*) AS n FROM task_photos WHERE checked_at IS NULL AND rejected_at IS NULL", one=True)["n"]}


@bp.route("/s/tasks/photo", methods=["POST"])
@student_required
def s_task_photo():
    """내 과제에만 올린다. 확인 전에는 다시 올리면 사진이 바뀐다."""
    sid = g.user["student_id"]
    key = request.form.get("key", "")
    task = next((r for r in sysdata.tasks(sysdata.code_of_student(sid)) if r["key"] == key), None)
    if task is None:
        abort(404)
    back = url_for("link.s_tasks")
    old = query("SELECT * FROM task_photos WHERE student_id = ? AND tkey = ?", (sid, key), one=True)
    if old and old["checked_at"]:
        flash("확인이 끝난 과제예요.", "error")
        return redirect(back)
    imgs = [f for f in request.files.getlist("image") if f and f.filename]
    fids = []
    try:
        if not imgs:
            raise ValueError("파일을 선택해 주세요.")
        if len(imgs) > MAX_TASK_PHOTOS:
            raise ValueError(f"사진은 {MAX_TASK_PHOTOS}장까지 올릴 수 있어요.")
        for f in imgs:
            fids.append(save_upload(f, IMAGE_EXTS))
    except ValueError as e:
        for fid in fids:
            delete_file(fid)
        flash(str(e), "error")
        return redirect(back)
    if old:                                                 # 다시 올리면 앞의 사진은 모두 지운다
        gone = [old["file_id"]] + _more_files([old["id"]]).get(old["id"], [])
        execute("UPDATE task_photos SET file_id = ?, created_at = datetime('now', 'localtime'), rejected_at = NULL WHERE id = ?", (fids[0], old["id"]))
        execute("DELETE FROM task_photo_files WHERE photo_id = ?", (old["id"],))
        for fid in gone:
            delete_file(fid)
        pid = old["id"]
    else:
        pid = execute("INSERT INTO task_photos (student_id, tkey, day, book, range, file_id) VALUES (?, ?, ?, ?, ?, ?)",
                      (sid, key, str(task["day"] or ""), str(task["book"]), str(task["range"]), fids[0]))
    for pos, fid in enumerate(fids[1:], start=2):
        execute("INSERT INTO task_photo_files (photo_id, file_id, pos) VALUES (?, ?, ?)", (pid, fid, pos))
    audit("task_photo", key[:80])
    flash("OMR 사진을 제출했어요.", "ok")
    return redirect(back)


@bp.route("/t/task-photos")
@staff_required
def t_task_photos():
    done = request.args.get("status") == "done"
    rows = query(f"""SELECT p.*, st.name, st.student_no, c.name AS cls FROM task_photos p
                     JOIN students st ON st.id = p.student_id JOIN classes c ON c.id = st.class_id
                     WHERE p.checked_at IS {'NOT NULL' if done else 'NULL AND p.rejected_at IS NULL'}
                     ORDER BY {'p.checked_at DESC' if done else 'p.created_at ASC'} LIMIT 300""")
    more = _more_files([r["id"] for r in rows])
    rows = [dict(r, files=[r["file_id"]] + more.get(r["id"], [])) for r in rows]
    n = query("SELECT SUM(checked_at IS NULL AND rejected_at IS NULL) AS w, SUM(checked_at IS NOT NULL) AS d FROM task_photos", one=True)
    return render_template("teacher/task_photos.html", rows=rows, done=done, n_wait=n["w"] or 0, n_done=n["d"] or 0)


@bp.route("/t/task-photos/<int:pid>/check", methods=["POST"])
@staff_required
def t_task_photo_check(pid):
    if not query("SELECT 1 FROM task_photos WHERE id = ?", (pid,), one=True):
        abort(404)
    if request.form.get("again"):                           # 사진을 읽을 수 없을 때: 학생의 과제 줄에 "다시 제출 요청"이 뜬다
        execute("UPDATE task_photos SET rejected_at = datetime('now', 'localtime'), checked_at = NULL, checked_by = ? WHERE id = ? AND checked_at IS NULL",
                (g.user["id"], pid))
        audit("task_photo_again", f"photo:{pid}")
        flash("다시 제출을 요청했어요.", "ok")
        return redirect(url_for("link.t_task_photos"))
    execute("UPDATE task_photos SET checked_at = datetime('now', 'localtime'), checked_by = ? WHERE id = ? AND checked_at IS NULL",
            (g.user["id"], pid))
    audit("task_photo_check", f"photo:{pid}")
    flash("확인 완료로 바꿨어요.", "ok")
    return redirect(url_for("link.t_task_photos"))


@bp.route("/s/attendance")
@student_required
def s_attendance():
    code = sysdata.code_of_student(g.user["student_id"])
    rows = sysdata.attendance(code)
    count = {}
    for r in rows:
        count[r["status"] or "미확인"] = count.get(r["status"] or "미확인", 0) + 1
    # 그날 우리 반 수업이 시작한 시각 (진도표의 수업 칸). 지각인지 한눈에 견줄 수 있게 등원 시각 옆에 적는다
    starts = {}
    for r in query("""SELECT x.day, MIN(t.starts) AS starts FROM sessions x JOIN timetable t ON t.id = x.slot_id
                      WHERE x.class_id = (SELECT class_id FROM students WHERE id = ?) AND x.status != '휴강' GROUP BY x.day""", (g.user["student_id"],)):
        starts[r["day"]] = r["starts"]
    return render_template("student/attendance.html", code=code, rows=rows, count=count, starts=starts)
