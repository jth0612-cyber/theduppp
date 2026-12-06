"""공부 도구: 오답 노트, 시간표·D-day, 과제 제출함, 성적 리포트.
학생 화면(/s/...)과 선생님 화면(/t/...)을 함께 둔다. 학생은 본인 기록과 본인 반 자료만 본다."""
import json
import os
import re
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

import analysis
import taskkit
from db import execute, get_setting, query, set_setting
from security import (IMAGE_EXTS, audit, delete_file, login_required, save_upload, student_required,
                      staff_required)

bp = Blueprint("study", __name__)

# 학생이 고르는 틀린 이유 (여러 개 고른다): 키, 화면 문장, 모아 볼 때의 짧은 이름, 분석과 첨삭이 쓰는 유형(exams.ERR_TYPES).
# 고른 것 중 이 순서로 맨 앞 것의 유형이 대표로 wrong_notes.reason 에 들어가 분석(exams._reason_sources)이 그대로 읽는다.
# 화면에 보이는 순서: 개념 셋, 읽기와 해석 셋, 계산, 시간 (운영자 결정 2026-11-29). 문장은 운영자가 정한 그대로 둔다.
# (키, 문장, 짧은 이름, 대표 유형)
WRONG_REASONS = [
    ("approach", "문제 접근 방법을 아예 떠올리지 못했어요.", "접근 못 함", "개념 부족"),
    ("concept", "개념 자체를 몰랐거나 잘못 알고 있었어요.", "개념 모름", "개념 부족"),
    ("apply", "개념은 아는데 이 문제에 연결하지 못했어요.", "개념 적용", "개념 부족"),
    ("cond", "발문이나 단서 조건을 잘못 읽거나 놓쳤어요.", "조건 독해", "조건 독해"),
    ("data", "주어진 자료(표, 그림, 그래프)를 잘못 읽거나 놓쳤어요.", "자료 해석", "자료 해석"),
    ("choice", "선지의 내용을 잘못 읽었어요.", "선지 오독", "조건 독해"),
    ("calc", "계산을 실수했어요.", "계산 실수", "계산 실수"),
    ("time", "시간이 부족해서 찍었어요.", "시간 부족", "시간 부족"),
]
# 여러 개를 골랐을 때 대표 유형을 정하는 우선순위. 화면 순서와 따로 둔다:
# 화면 순서를 바꿔도 지난 기록의 대표 유형 집계가 달라지지 않게 예전 화면 순서를 그대로 남긴다.
REASON_PRIORITY = ("approach", "concept", "apply", "cond", "data", "calc", "choice", "time")
TASK_EXTS = IMAGE_EXTS | {"pdf"}
WEEKDAYS = "월화수목금토일"
UNITS = ["과학의 기초", "물질과 규칙성", "시스템과 상호작용", "변화와 다양성", "환경과 에너지", "과학과 미래사회"]


def _me():
    s = query("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id = s.class_id
                 WHERE s.id = ? AND s.active = 1""", (g.user["student_id"],), one=True)
    if s is None:
        abort(403)
    return s


def _parse_day(raw, default=None):
    try:
        return date.fromisoformat((raw or "").strip())
    except ValueError:
        return default



def dday_info():
    """설정된 수능일까지 남은 날. 없으면 None."""
    d = _parse_day(get_setting("exam_day"))
    if d is None:
        return None
    left = (d - date.today()).days
    return {"day": d.isoformat(), "left": left, "label": get_setting("exam_label", "수능")}


BREAK_AHEAD = 21       # 휴강 예정은 시작 3주 전부터 알린다


def breaks_for(class_id, ahead=BREAK_AHEAD):
    """이 반(또는 모든 반) 휴강 중 아직 끝나지 않았고 ahead 일 안에 시작하는 것. 지금 휴강 중이면 now=True."""
    today = date.today()
    rows = query("""SELECT * FROM class_breaks WHERE (class_id IS NULL OR class_id = ?) AND ends >= ? AND starts <= ?
                    ORDER BY starts""", (class_id, today.isoformat(), (today + timedelta(days=ahead)).isoformat()))
    out = []
    for r in rows:
        back = date.fromisoformat(r["ends"]) + timedelta(days=1)
        out.append(dict(r, now=r["starts"] <= today.isoformat(), back=back.isoformat(), back_left=(back - today).days))
    return out


def _week_off(brks):
    """이번 주 요일(0~6) 중 휴강인 날."""
    monday = date.today() - timedelta(days=date.today().weekday())
    days = [(monday + timedelta(days=i)).isoformat() for i in range(7)]
    return {i for i, d in enumerate(days) if any(b["starts"] <= d <= b["ends"] for b in brks)}


TONE_ORDER = [2, 0, 1, 5, 4, 6, 3, 7]   # 하늘, 벚꽃, 말차, 귤, 등꽃, 청록, 유자, 벽돌


def class_slots(class_id):
    """반 시간표. 수업 이름마다 다른 색을 순서대로 붙인다(같은 이름은 같은 색, 8개까지 겹치지 않음)."""
    rows = query("SELECT * FROM timetable WHERE class_id = ? ORDER BY weekday, starts, id", (class_id,))
    tones = {}
    for r in rows:
        key = r["title"].replace(" ", "")
        if key not in tones:
            tones[key] = TONE_ORDER[len(tones) % len(TONE_ORDER)]
    return [dict(r, tone=tones[r["title"].replace(" ", "")]) for r in rows]


def my_slots(user_id):
    return [dict(r) for r in query("SELECT * FROM my_timetable WHERE user_id = ? ORDER BY weekday, starts, id", (user_id,))]


def today_classes(user_id):
    """오늘 요일의 내 시간표 (시작 시간 순)."""
    wd = date.today().weekday()
    return [s for s in my_slots(user_id) if s["weekday"] == wd]


# =====================================================================
# 2. 오답 노트 (시험 분석에서 틀린 문항 자동 정리)
# =====================================================================

def wrong_list(user_id):
    from views.books import _stats
    import exams
    u = query("SELECT student_id FROM users WHERE id = ?", (user_id,), one=True)
    if u and u["student_id"]:
        exams.sync_entries(student_id=u["student_id"])
    entries = query("""SELECT e.*, m.round_no, m.title AS mtitle, m.answer_key, m.points, m.n_items, m.full_score,
                              m.book_id, b.title AS book_title, b.kind, m.id AS mid
                       FROM mock_entries e JOIN mocks m ON m.id = e.mock_id JOIN books b ON b.id = m.book_id
                       WHERE e.user_id = ? AND e.mode = 'answers' AND e.score IS NOT NULL AND m.open = 1
                       ORDER BY e.updated_at DESC""", (user_id,))
    notes = {(n["mock_id"], n["item_no"]): n for n in query("SELECT * FROM wrong_notes WHERE user_id = ?", (user_id,))}
    asked = {r["mock_id"] for r in query("SELECT mock_id FROM wrong_checks WHERE user_id = ?", (user_id,))}
    groups = []
    for e in entries:
        key, points = json.loads(e["answer_key"]), json.loads(e["points"])
        wrong = analysis.wrong_items(e["answers"], key)
        stats = _stats({**dict(e), "id": e["mid"]})
        rates = {it["no"]: it["wrong_pct"] for it in stats["items"]}      # 그 회차를 본 전체 학생 기준
        # 반 오답률을 앞에 둔다 (운영자 결정 2026-11-27). 반 응시자가 적으면 exams 의 기준대로 보여 주지 않는다.
        cs = exams.class_stats(e["mid"])
        mine_row = next((x for x in cs["rows"] if u and x["student_id"] == u["student_id"]), None)
        st = cs["cls"].get(mine_row["cls"]) if mine_row else None
        cls_rates = st["wrong"] if st and st["n"] >= exams.SET["min_n"] else None
        info = (exams.load_mock(e["mid"]) or {}).get("info", {})
        items = []
        for no in wrong:
            n = notes.get((e["mid"], no))
            items.append({"no": no, "mine": e["answers"][no - 1], "points": points[no - 1],
                          "answer": key[no - 1], "unit": info.get(no, {}).get("unit", ""),
                          "rate": rates.get(no), "rate_cls": round(cls_rates[no - 1]) if cls_rates else None,
                          "reasons": [k for k in (n["reasons"] if n else "").split(",") if k]})
        done = sum(1 for it in items if it["reasons"])                                # 이유를 고른 문항 수
        groups.append({"mock_id": e["mid"], "kind": e["kind"], "round": e["round_no"],
                       "state": "left" if done < len(wrong) else "ask" if e["mid"] not in asked else "done",
                       "title": f"{e['book_title']} {e['round_no']}회", "score": e["score"],
                       "full": e["full_score"], "rows": items, "total": len(wrong), "n_items": e["n_items"],
                       "done": done,
                       "asked": e["mid"] in asked})                                # 맞힌 문항 물음까지 답했는가
    return groups


@bp.route("/s/wrong")
@student_required
def wrong_notes():
    """오답 기록: 회차마다 남은 것을 보여 준다. 회차를 누르면 그 회차 성적표의 오답 분석으로 간다.
    view=open(홈에서 옴)이면 종류를 가르지 않고 남은 회차만 보인다: 종류마다 가장 최근 회차를 위에, 그 전 것은 접어 둔다."""
    groups = wrong_list(g.user["id"])
    view = request.args.get("view")                             # 남은 회차가 있으면 남은 회차부터 보인다 (2026-11-30 운영자 결정). 전체는 view=all
    only_open = view == "open" or (view is None and not request.args.get("kind") and any(gr["state"] != "done" for gr in groups))
    kind = analysis.kind_arg(request.args.get("kind"), groups[0]["kind"] if groups else "복습 테스트")   # 탭: 복습 테스트 / 모의고사
    kind_counts = {k: sum(1 for gr in groups if gr["kind"] == k) for k in analysis.KIND_KEYS.values()}
    latest = {}
    for gr in groups:
        if gr["kind"] not in latest or gr["round"] > latest[gr["kind"]]["round"]:
            latest[gr["kind"]] = gr
    recent, past = [], []
    n_open = sum(1 for gr in groups if gr["state"] != "done")
    if only_open:
        left = sorted((gr for gr in groups if gr["state"] != "done"), key=lambda gr: (gr["kind"] != "복습 테스트", -gr["round"]))
        recent = [gr for gr in left if latest[gr["kind"]] is gr]
        past = sorted((gr for gr in left if latest[gr["kind"]] is not gr), key=lambda gr: -gr["round"])
        groups = []
    else:
        groups = [gr for gr in groups if gr["kind"] == kind]
    picked = [k for gr in groups for it in gr["rows"] for k in it["reasons"]]
    reason_counts = [{"reason": short, "n": picked.count(k)} for k, _, short, _ in WRONG_REASONS if k in picked]
    reason_counts.sort(key=lambda r: -r["n"])
    import sysdata
    code = sysdata.code_of_student(g.user["student_id"])
    sys_groups = sysdata.wrong_notes(code)
    if only_open:
        sys_groups = [dict(gr, items=[i for i in gr["items"] if i["redo"] != "맞힘"]) for gr in sys_groups]
        sys_groups = [gr for gr in sys_groups if gr["items"]]
    return render_template("study/wrong.html", kind=kind, kind_key=next(k for k, v in analysis.KIND_KEYS.items() if v == kind),
                           kind_counts=kind_counts, groups=groups, recent=recent, past=past, reason_counts=reason_counts, n_picked=len(picked),
                           only_open=only_open, n_open=n_open, fmt=analysis._fmt, code=code, sys_groups=sys_groups,
                           sys_types=sysdata.type_counts(sysdata.wrong_notes(code)), sfmt=sysdata.fmt)


def _nos(raw):
    return [int(x) for x in raw.split(",") if x]


def record_for(uid, mid, wrong_nos, n_items):
    """성적표의 오답 분석 안에서 쓰는 한 회차의 오답 기록 (student/analysis.html, static/wrong_record.js).
    reasons: 문항별로 고른 이유, common: 이 문항을 틀린 다른 수강생들이 많이 선택한 이유(짧은 이름 셋까지)와 남긴 사람 수,
    right: 맞힌 문항 번호, info: 문항별 단원과 핵심 개념, state: left(이유 남음) / ask(맞힌 문항 확인 남음) / done."""
    import exams
    short = {k: sh for k, _, sh, _ in WRONG_REASONS}
    order = [k for k, *_ in WRONG_REASONS]
    reasons = {no: [] for no in wrong_nos}
    others = {no: [] for no in wrong_nos}
    for n in query("SELECT user_id, item_no, reasons FROM wrong_notes WHERE mock_id = ? AND reasons != ''", (mid,)):
        if n["item_no"] not in reasons:
            continue
        keys = [k for k in n["reasons"].split(",") if k in short]
        if n["user_id"] == uid:
            reasons[n["item_no"]] = keys
        else:
            others[n["item_no"]].append(keys)
    common = {}
    for no, rows in others.items():
        flat = [k for keys in rows for k in keys]
        top = sorted({k for k in flat}, key=lambda k: (-flat.count(k), order.index(k)))[:3]
        if top:
            common[no] = {"n": len(rows), "top": [short[k] for k in top]}
    chk = query("SELECT * FROM wrong_checks WHERE user_id = ? AND mock_id = ?", (uid, mid), one=True)
    left = [no for no in sorted(wrong_nos) if not reasons[no]]
    mine = [k for keys in reasons.values() for k in keys]
    top = [{"reason": short[k], "nos": [no for no in sorted(wrong_nos) if k in reasons[no]]}
           for k in sorted(set(mine), key=lambda k: (-mine.count(k), order.index(k)))[:3]]
    info = (exams.load_mock(mid) or {}).get("info", {})
    return {"reasons": reasons, "common": common, "left": left, "top": top,
            "asked": chk is not None, "unsure": _nos(chk["unsure"]) if chk else [], "guess": _nos(chk["guess"]) if chk else [],
            "detail": exams.load_parts(chk["detail"]) if chk else {"unsure": {}, "guess": {}}, "parts": exams.PARTS,
            "right": [no for no in range(1, n_items + 1) if no not in wrong_nos],
            "info": {no: " ".join(x for x in (d.get("unit", ""), d.get("concept", "")) if x) for no, d in info.items()},
            "state": "left" if left else "ask" if chk is None else "done"}


@bp.route("/s/wrong/<int:mid>", methods=["GET", "POST"])
@student_required
def wrong_check(mid):
    """한 회차의 오답 기록을 저장한다. 화면은 성적표의 오답 분석 안에 있다 (student/analysis.html, static/wrong_record.js).
    문항 하나를 고를 때마다 item=번호, auto=1 로 그 문항만 저장하고, 맞힌 문항 판은 lucky 와 번호들로 한 번에 저장한다."""
    uid = g.user["id"]
    e = query("""SELECT e.answers, m.answer_key, m.n_items FROM mock_entries e JOIN mocks m ON m.id = e.mock_id
                 WHERE e.user_id = ? AND e.mock_id = ? AND e.mode = 'answers' AND e.score IS NOT NULL AND m.open = 1""", (uid, mid), one=True)
    if e is None:
        abort(404)
    back = url_for("books.analysis_home", mock=mid) + "#wr"
    if request.method == "GET":                               # 예전 주소(오답 체크 화면)로 들어오면 성적표로 보낸다
        return redirect(back)
    wrong = set(analysis.wrong_items(e["answers"], json.loads(e["answer_key"])))
    type_of = {k: t for k, _, _, t in WRONG_REASONS}
    only = request.form.get("item", type=int)
    for no in sorted(wrong):
        if only and no != only:
            continue
        got = set(request.form.getlist(f"r{no}"))
        picked = [k for k in REASON_PRIORITY if k in got]
        if picked:
            execute("""INSERT INTO wrong_notes (user_id, mock_id, item_no, reason, reasons) VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(user_id, mock_id, item_no) DO UPDATE SET reason = excluded.reason, reasons = excluded.reasons""",
                    (uid, mid, no, type_of[picked[0]], ",".join(picked)))
        elif only:                                           # 고른 것을 모두 풀었다: 안 고른 문항으로 되돌린다
            execute("UPDATE wrong_notes SET reason = '', reasons = '' WHERE user_id = ? AND mock_id = ? AND item_no = ?", (uid, mid, no))
    lucky = request.form.get("lucky")
    if lucky in ("0", "1"):
        def right(name):                                     # 맞힌 문항 번호만 받는다
            ns = {int(x) for x in request.form.getlist(name) if x.isdigit()} if lucky == "1" else set()
            return ",".join(str(n) for n in sorted(ns) if 1 <= n <= e["n_items"] and n not in wrong)
        unsure = right("unsure")
        guess = ",".join(n for n in right("guess").split(",") if n and n not in unsure.split(","))   # 둘 다 고르면 '확신 없음'만
        # 번호마다 어느 부분이었는지 (du<번호>, dg<번호>). 고른 번호의 것만, 아는 열쇠만 남긴다
        import exams
        ok = dict(exams.PARTS)
        detail = {name: {no: [k for k in dict.fromkeys(request.form.getlist(f"{pre}{no}")) if k in ok] for no in raw.split(",") if no}
                  for name, pre, raw in (("unsure", "du", unsure), ("guess", "dg", guess))}
        detail = {name: {no: ks for no, ks in d.items() if ks} for name, d in detail.items()}
        execute("""INSERT INTO wrong_checks (user_id, mock_id, unsure, guess, detail) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT(user_id, mock_id) DO UPDATE SET unsure = excluded.unsure, guess = excluded.guess, detail = excluded.detail,
                   done_at = datetime('now', 'localtime')""",
                (uid, mid, unsure, guess, json.dumps(detail, ensure_ascii=False) if any(detail.values()) else ""))
    if request.form.get("auto"):
        return "", 204
    if lucky in ("0", "1"):
        left = query("SELECT COUNT(*) AS n FROM wrong_notes WHERE user_id = ? AND mock_id = ? AND reasons != ''", (uid, mid), one=True)["n"]
        flash("오답 기록을 마쳤어요." if left >= len(wrong) else f"맞힌 문항은 저장했어요. 이유 {len(wrong) - left}문항이 남았어요.", "ok")
    return redirect(back)


def _classes():
    return query("SELECT id, name FROM classes WHERE archived = 0 ORDER BY name")


# =====================================================================
# 5. 시간표 · D-day
# =====================================================================

def _valid_time(t):
    return len(t) == 5 and t[2] == ":" and t[:2].isdigit() and t[3:].isdigit() and int(t[:2]) < 24 and int(t[3:]) < 60


TT_STEP = 10            # 격자 한 칸 = 10분
TT_FIRST, TT_LAST = 7, 24   # 고를 수 있는 시간 범위 (07:00 ~ 24:00)


def _mins(t):
    return int(t[:2]) * 60 + int(t[3:])


def _tt_grid(slots, off=()):
    """에브리타임처럼 요일 × 시간 격자. 칸 위치는 CSS 클래스(tt-rN, tt-spN, tt-cN)로만 정한다(CSP: 인라인 style 금지)."""
    first = min([_mins(s["starts"]) // 60 for s in slots] + [9])
    last = max([-(-_mins(s["ends"]) // 60) for s in slots] + [22])
    first, last = max(TT_FIRST, first), min(TT_LAST, last)
    days = list(range(5)) + [d for d in (5, 6) if any(s["weekday"] == d for s in slots)]
    if 5 not in days:
        days.append(5)                                   # 토요일은 늘 보여 준다 (재수생은 토요일도 공부)
    days.sort()
    col = {d: i + 1 for i, d in enumerate(days)}
    blocks = []
    for s in slots:
        if s["weekday"] not in col:
            continue
        st = max(_mins(s["starts"]), first * 60)
        en = min(_mins(s["ends"]), last * 60)
        r0 = (st - first * 60) // TT_STEP + 1
        span = max(3, -(-(en - st) // TT_STEP))
        blocks.append(dict(s, r=r0, sp=span, c=col[s["weekday"]], short=span < 6))
    hours = list(range(first, last))
    return {"days": [{"i": d, "label": WEEKDAYS[d], "c": col[d], "today": d == date.today().weekday(), "off": d in off} for d in days],
            "hours": [{"h": h, "r": (h - first) * 60 // TT_STEP + 1} for h in hours], "blocks": blocks,
            "rows": (last - first) * 60 // TT_STEP, "first": first, "ncols": len(days)}


def _slot_form():
    """시간표 칸 입력값 확인. 돌려주는 값: (요일 목록, 시작, 끝, 이름, 장소, 색) 또는 오류 문장."""
    days = sorted({int(x) for x in request.form.getlist("weekday") if x.isdigit() and 0 <= int(x) <= 6})
    starts, ends = request.form.get("starts", ""), request.form.get("ends", "")
    title = request.form.get("title", "").strip()[:30]
    room = request.form.get("room", "").strip()[:30]
    tone = request.form.get("tone", type=int)
    if not title:
        return "이름을 입력해 주세요."
    if not days:
        return "요일을 하나 이상 선택해 주세요."
    if not (_valid_time(starts) and _valid_time(ends)):
        return "시작 및 끝 시간을 확인해 주세요."
    if starts >= ends:
        return "끝나는 시간이 시작 시간보다 뒤여야 해요."
    if starts < f"{TT_FIRST:02d}:00" or (ends > "24:00"):
        return "07:00부터 24:00 사이로 입력해 주세요."
    return days, starts, ends, title, room, tone if tone is not None and 0 <= tone < 8 else None


def _overlap(uid, wd, starts, ends, skip=None):
    return query("""SELECT title, starts, ends FROM my_timetable WHERE user_id = ? AND weekday = ? AND id != ?
                    AND starts < ? AND ends > ? LIMIT 1""", (uid, wd, skip or 0, ends, starts), one=True)


def _auto_tone(uid, title):
    """같은 이름은 같은 색, 새 이름은 아직 안 쓴 색부터."""
    same = query("SELECT tone FROM my_timetable WHERE user_id = ? AND REPLACE(title, ' ', '') = ? LIMIT 1",
                 (uid, title.replace(" ", "")), one=True)
    if same:
        return same["tone"]
    used = [r["tone"] for r in query("SELECT DISTINCT tone FROM my_timetable WHERE user_id = ?", (uid,))]
    return next((t for t in TONE_ORDER if t not in used), TONE_ORDER[len(used) % len(TONE_ORDER)])


@bp.route("/s/timetable", methods=["GET", "POST"])
@student_required
def timetable():
    me = _me()
    uid = g.user["id"]
    if request.method == "POST":
        got = _slot_form()
        if isinstance(got, str):
            flash(got, "error")
        else:
            days, starts, ends, title, room, tone = got
            clash = next(((d, c) for d in days if (c := _overlap(uid, d, starts, ends))), None)
            if clash:
                d, c = clash
                flash(f"{WEEKDAYS[d]}요일 {c['starts']}–{c['ends']} '{c['title']}'과 겹쳐요.", "error")
            else:
                tone = _auto_tone(uid, title) if tone is None else tone
                for d in days:
                    execute("INSERT INTO my_timetable (user_id, weekday, starts, ends, title, room, tone) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (uid, d, starts, ends, title, room, tone))
                flash(f"{', '.join(WEEKDAYS[d] for d in days)}요일 {starts}–{ends}에 '{title}'을 추가했어요.", "ok")
        return redirect(url_for("study.timetable"))
    slots = my_slots(uid)
    hm = datetime.now().strftime("%H:%M")
    today = [s for s in slots if s["weekday"] == date.today().weekday()]
    current = next((s for s in today if s["starts"] <= hm < s["ends"]), None)
    upnext = next((s for s in today if s["starts"] > hm), None)
    class_has = bool(me["class_id"]) and bool(query("SELECT 1 FROM timetable WHERE class_id = ? LIMIT 1", (me["class_id"],), one=True))
    brks = breaks_for(me["class_id"])
    from views.schedule import student_week
    wk = student_week(g.user["student_id"]) if g.user["student_id"] else None   # 이번 주차 진도·받을 교재 (수업 일정)
    return render_template("study/timetable.html", grid=_tt_grid(slots, _week_off(brks)), dday=dday_info(), brks=brks, me=me, weekdays=WEEKDAYS,
                           current=current, upnext=upnext, has_slots=bool(slots), class_has=class_has and not slots, wk=wk)


@bp.route("/s/timetable/<int:tid>", methods=["POST"])
@student_required
def timetable_edit(tid):
    uid = g.user["id"]
    row = query("SELECT * FROM my_timetable WHERE id = ? AND user_id = ?", (tid, uid), one=True)
    if row is None:
        abort(404)
    if request.form.get("action") == "delete":
        execute("DELETE FROM my_timetable WHERE id = ?", (tid,))
        flash(f"'{row['title']}'을 삭제했어요.", "ok")
        return redirect(url_for("study.timetable"))
    got = _slot_form()
    if isinstance(got, str):
        flash(got, "error")
        return redirect(url_for("study.timetable"))
    days, starts, ends, title, room, tone = got
    wd = days[0]
    c = _overlap(uid, wd, starts, ends, skip=tid)
    if c:
        flash(f"{WEEKDAYS[wd]}요일 {c['starts']}–{c['ends']} '{c['title']}'과 겹쳐요.", "error")
    else:
        execute("UPDATE my_timetable SET weekday = ?, starts = ?, ends = ?, title = ?, room = ?, tone = ? WHERE id = ?",
                (wd, starts, ends, title, room, row["tone"] if tone is None else tone, tid))
        flash("수정했어요.", "ok")
    return redirect(url_for("study.timetable"))


@bp.route("/s/timetable/import", methods=["POST"])
@student_required
def timetable_import():
    """처음 시작할 때만: 예전에 선생님이 넣어 둔 반 시간표를 내 시간표로 한 번에 가져온다."""
    me, uid = _me(), g.user["id"]
    if query("SELECT 1 FROM my_timetable WHERE user_id = ? LIMIT 1", (uid,), one=True):
        flash("이미 내 시간표가 있어요.", "error")
        return redirect(url_for("study.timetable"))
    rows = class_slots(me["class_id"]) if me["class_id"] else []
    for r in rows:
        execute("INSERT INTO my_timetable (user_id, weekday, starts, ends, title, room, tone) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (uid, r["weekday"], r["starts"], r["ends"], r["title"], r["room"], r["tone"]))
    flash(f"반 시간표 {len(rows)}칸을 가져왔어요.", "ok")
    return redirect(url_for("study.timetable"))


@bp.route("/t/timetable", methods=["GET", "POST"])
@staff_required
def t_timetable():
    """주요 일정: 수능 D-day 및 휴강 설정 (시간표는 학생이 각자 만든다)."""
    if request.method == "POST" and request.form.get("action") == "break_del":
        execute("DELETE FROM class_breaks WHERE id = ?", (request.form.get("id", type=int),))
        flash("휴강을 삭제했어요.", "ok")
        return redirect(url_for("study.t_timetable"))
    if request.method == "POST" and request.form.get("action") == "break_add":
        s, e = _parse_day(request.form.get("starts")), _parse_day(request.form.get("ends"))
        cid = request.form.get("class_id", type=int)
        if cid and not query("SELECT 1 FROM classes WHERE id = ?", (cid,), one=True):
            abort(404)
        if s is None or e is None or e < s:
            flash("휴강 시작일과 종료일을 확인해 주세요.", "error")
        else:
            execute("INSERT INTO class_breaks (class_id, starts, ends, note) VALUES (?, ?, ?, ?)",
                    (cid or None, s.isoformat(), e.isoformat(), request.form.get("note", "").strip()[:40]))
            audit("break_add", f"class:{cid or 'all'} {s}~{e}")
            flash(f"{s.isoformat()}~{e.isoformat()} 휴강을 추가했어요.", "ok")
        return redirect(url_for("study.t_timetable"))
    if request.method == "POST":
        d = _parse_day(request.form.get("exam_day"))
        label = request.form.get("exam_label", "").strip()[:20] or "수능"
        if d is None:
            flash("날짜를 확인해 주세요.", "error")
        else:
            set_setting("exam_day", d.isoformat())
            set_setting("exam_label", label)
            flash(f"{label} 날짜를 {d.isoformat()}로 설정했어요.", "ok")
        return redirect(url_for("study.t_timetable"))
    breaks = query("""SELECT b.*, c.name AS class_name FROM class_breaks b LEFT JOIN classes c ON c.id = b.class_id
                      WHERE b.ends >= ? ORDER BY b.starts""", (date.today().isoformat(),))
    classes = query("SELECT id, name FROM classes WHERE archived = 0 AND is_test = 0 ORDER BY track, name")
    return render_template("study/t_timetable.html", cid=None, dday=dday_info(), exam_label=get_setting("exam_label", "수능"),
                           breaks=breaks, classes=classes, today=date.today().isoformat())


# =====================================================================
# 6. 성적 리포트 (선생님: 학생별 / 학생: 내 리포트). 인쇄하면 A4 한 장 흐름
# =====================================================================

def build_report(student_id):
    from views.books import _stats
    from views.teacher import _score_chart
    s = query("""SELECT s.*, c.name AS class_name FROM students s JOIN classes c ON c.id = s.class_id WHERE s.id = ?""",
              (student_id,), one=True)
    if s is None:
        abort(404)
    user = query("SELECT id FROM users WHERE student_id = ?", (student_id,), one=True)
    import exams
    from collections import Counter
    hist = exams.history(student_id)   # OMR 결과(exam_results, 학생 기준). 계정이 없는 학생도 나온다 (학생 상세·학부모 리포트와 같은 출처)
    mocks, focus = [], None
    for h in hist:
        m = h["mock"]
        if m["is_practice"]:
            continue
        st = _stats(m)
        score = h["r"]["score"]
        mocks.append({"title": f"{m['book_title']} {m['round_no']}회", "score": score, "full": m["full_score"],
                      "grade": analysis.grade_for(score, st["cuts"]), "n": st["n"], "n_items": m["n_items"], "n_wrong": len(h["wrong"]), "wrong": h["wrong"], "kind": m["kind"], "unsure": h["unsure"], "unsure_txt": h.get("unsure_txt", ""), "guess_txt": h.get("guess_txt", ""), "guess": h["guess"],
                      "rate": round(100 * score / m["full_score"]) if m["full_score"] else None, "date": m["exam_date"] or "",
                      "avg": h["st"]["avg"], "all_avg": h["all"]["avg"]})
    reasons = [{"reason": t, "n": n} for t, n in Counter(   # 대표 이유: 학생 선택 > 조교 첨삭 > 자동 분석 (exams.pick_reason)
        a["type"] for h in hist for a in h["wrongs"] if a["type"]).most_common()]
    if user:
        uid = user["id"]
        focus = query("""SELECT COALESCE(SUM(minutes), 0) AS m, COUNT(*) AS n FROM focus_logs
                         WHERE user_id = ? AND ended_at >= date('now', 'localtime', '-27 days')""", (uid,), one=True)
    import sysdata
    code = sysdata.code_of_student(student_id)
    sys_scores = sysdata.scores(code)
    chart = _score_chart([{"pct": round(100 * m["score"] / m["full"], 1), "label": m["title"], "date": ""} for m in mocks if m["full"]])
    if sys_scores:                                   # 조교 시스템 성적이 있으면 그것으로 흐름을 그린다
        chart = _score_chart([{"pct": r["pct"], "label": r["name"], "date": r["day"]} for r in sys_scores if r["pct"] is not None])
    from views.care import rate_chart
    kinds = []                                       # 복습 테스트와 모의고사는 따로 (인쇄라 탭 대신 칸을 나눈다)
    for k in analysis.KIND_KEYS.values():
        rows = [m for m in mocks if m["kind"] == k]
        if rows:
            kinds.append({"kind": k, "rows": rows, "chart": rate_chart(list(reversed(rows)))})
    # 맨 위 요약: 줄글이나 표를 읽지 않아도 지금 상태가 보이게 (이름, 큰 값, 덧말)
    units = sysdata.report(code)
    types = sysdata.type_counts(sysdata.wrong_notes(code))
    summary = []
    for kd in kinds:
        from views.care import score_parts
        rows = kd["rows"]; last = rows[-1]; prev = rows[-2] if len(rows) > 1 else None
        v, top, unit = score_parts(last)                       # 복습 테스트는 맞힌 문항 수, 모의고사는 점수 (환산하지 않는다)
        # 직전 시험과 견주는 글은 적지 않는다 (2026-11-30 운영자 지시)
        summary.append({"k": f"최근 {kd['kind']}", "v": f"{analysis._fmt(v)}", "unit": f"/{analysis._fmt(top)}{unit}", "sub": ""})
    top = (types[0] if types else None) or ((reasons[0]["reason"], reasons[0]["n"]) if reasons else None)
    if top:
        summary.append({"k": "가장 많이 틀린 이유", "v": top[0], "unit": "", "sub": f"{top[1]}문항", "text": True})
    if units:
        season = sorted(units)[-1]
        low = min((u for u in units[season] if u.get("pct") is not None), key=lambda u: u["pct"], default=None)
        if low:
            summary.append({"k": "약한 단원", "v": low["unit"], "unit": "", "sub": f"맞힌 비율 {round(low['pct'])}%", "text": True})
    return {"s": s, "chart": chart, "mocks": mocks, "kinds": kinds, "reasons": reasons, "focus": focus, "summary": summary,
            "today": date.today().isoformat(), "code": code, "sys_scores": sys_scores,
            "units": units, "learn": sysdata.learn_type(code), "study": sysdata.study_type(code),
            "sys_types": types, "sfmt": sysdata.fmt}


@bp.route("/t/students/<int:sid>/report")
@staff_required
def t_report(sid):
    audit("report_view", f"student:{sid}")
    return render_template("study/report.html", r=build_report(sid), fmt=analysis._fmt, teacher=True)


@bp.route("/s/report")
@student_required
def s_report():
    return render_template("study/report.html", r=build_report(g.user["student_id"]), fmt=analysis._fmt, teacher=False)


# =====================================================================
# 8. 자주 묻는 질문(FAQ) 고정
# =====================================================================

@bp.route("/t/questions/<int:qid>/faq", methods=["POST"])
@login_required(("teacher", "assistant"))
def t_faq(qid):
    q = query("SELECT id, faq, qtype FROM questions WHERE id = ?", (qid,), one=True)
    if q is None or q["qtype"] != "학습질문":
        abort(404)
    execute("UPDATE questions SET faq = ? WHERE id = ?", (0 if q["faq"] else 1, qid))
    flash("자주 묻는 질문에서 삭제했어요." if q["faq"] else "자주 묻는 질문으로 고정했어요.", "ok")
    return redirect(url_for("teacher.question_detail", qid=qid))


# =====================================================================
# 9. 내 공부: 오늘 요약, 주간 공부 순위, 일별 이용 시간, 학습 진도
# =====================================================================

def _day_chart(days, avg):
    """일별 이용 시간 막대(집중·통과 Quiz·영단어 쌓기) + 공부한 학생 평균 꺾은선. 단위 분."""
    import progress
    w, h, left, right, top, bottom = 420, 230, 34, 8, 12, 28
    peak = max([d["total"] for d in days] + list(avg.values()) + [30])
    step = 30 if peak <= 150 else 60 if peak <= 300 else 120
    ymax = -(-peak // step) * step
    pw, ph = w - left - right, h - top - bottom
    slot = pw / len(days)
    bw = min(34, slot * 0.5)
    y = lambda v: top + ph * (1 - v / ymax)
    bars, line = [], []
    for i, d in enumerate(days):
        cx = left + slot * (i + 0.5)
        base = 0
        for k, _ in progress.KINDS:
            if d[k]:
                bars.append({"k": k, "x": round(cx - bw / 2, 1), "y": round(y(base + d[k]), 1),
                             "w": round(bw, 1), "h": round(y(base) - y(base + d[k]), 1)})
                base += d[k]
        if d["day"] in avg:
            line.append({"x": round(cx, 1), "y": round(y(avg[d["day"]]), 1)})
    return {"w": w, "h": h, "left": left, "right": w - right, "bottom": top + ph, "bars": bars, "line": line,
            "poly": " ".join(f"{p['x']},{p['y']}" for p in line),
            "ticks": [{"v": v, "y": round(y(v), 1)} for v in range(0, ymax + 1, step)],
            "labels": [{"x": round(left + slot * (i + 0.5), 1), "t": f"{int(d['day'][5:7])}.{int(d['day'][8:])}",
                        "m": d["total"]} for i, d in enumerate(days)]}


def my_study(uid):
    import progress
    days = progress.daily(uid, 7)
    return {"sum": progress.today_summary(uid), "rank": progress.weekly_ranking(uid),
            "chart": _day_chart(days, progress.class_average(7)), "days": days, "kinds": progress.KINDS,
            "topics": progress.topic_progress(uid), "vocab": progress.vocab_progress(uid)}


@bp.route("/s/my")
@student_required
def s_my():
    me = query("""SELECT u.nickname, s.name, c.name AS class_name FROM users u LEFT JOIN students s ON s.id = u.student_id
                  LEFT JOIN classes c ON c.id = s.class_id WHERE u.id = ?""", (g.user["id"],), one=True)
    return render_template("study/my.html", me=me, m=my_study(g.user["id"]))


@bp.route("/s/my/timer", methods=["POST"])
@student_required
def s_my_timer():
    """내 공부 화면에서 직접 재는 공부 시간: 시작, 끝내기. 시간은 서버가 잰다."""
    import progress
    uid = g.user["id"]
    if request.form.get("action") == "start":
        focusing = query("""SELECT 1 FROM room_presence WHERE user_id = ? AND status = 'focus'
                             AND (julianday('now', 'localtime') - julianday(focus_since)) * 1440 < plan_min""", (uid,), one=True)
        if focusing:                                   # 같은 시간을 두 번 세지 않는다
            flash("소도시 명상에서 집중 중이에요. 집중을 끝낸 뒤 측정해 주세요.", "error")
        else:
            progress.timer_start(uid)
    else:
        sec = progress.timer_stop(uid)
        if sec is not None:
            h, m, s = sec // 3600, sec // 60 % 60, sec % 60
            took = (f"{h}시간 " if h else "") + (f"{m}분 " if h or m else "") + f"{s}초"
            if sec >= progress.TIMER_MIN_SEC:
                flash(f"{took} 기록했어요." + (" 한 번에 100분까지만 기록해요." if sec >= progress.TIMER_MAX_SEC else ""), "ok")
    return redirect(url_for("study.s_my"))


@bp.route("/s/my/reset", methods=["POST"])
@student_required
def s_my_reset():
    import progress
    import quiz
    topic = request.form.get("topic", "")
    if topic == "all":
        progress.reset(g.user["id"], list(quiz.TOPICS))
        flash("통과 Quiz 학습 진도를 모두 초기화했어요.", "ok")
    elif topic in quiz.TOPICS:
        progress.reset(g.user["id"], [topic])
        flash(f"TOPIC {topic} 진도를 초기화했어요.", "ok")
    else:
        abort(400)
    return redirect(url_for("study.s_my") + "#progress")


@bp.route("/s/basic", methods=["GET", "POST"])
@student_required
def basic():
    """통합과학 기본 설문 (basic.py). 가입 뒤 맨 처음. 현장 강의에서 종이로 냈으면 답하지 않고 넘어간다."""
    import basic as b
    if g.user["need_diag"] != 2:
        return redirect(url_for("study.diag"))
    if request.method == "POST" and request.form.get("onsite") == "1":
        b.save(g.user["id"], onsite=True)
        audit("basic_onsite", f"user:{g.user['id']}")
        return redirect(url_for("study.diag"))
    if request.method == "GET" and not request.args.get("form"):
        s = query("SELECT name FROM students WHERE id = ?", (g.user["student_id"],), one=True)
        return render_template("study/basic.html", ask=True, me_name=s["name"] if s else "")
    ans, miss = b.read_form(request.form)
    if request.method == "POST" and not miss:
        b.save(g.user["id"], ans)
        audit("basic_done", f"user:{g.user['id']}")
        return redirect(url_for("study.diag"))
    return render_template("study/basic.html", ask=False, b=b, ans=ans, miss=miss if request.method == "POST" else []), (400 if request.method == "POST" else 200)


@bp.route("/s/diag", methods=["GET", "POST"])
@student_required
def diag():
    """시험지 유형 진단 (diag.py). 새 학생은 이걸 마쳐야 다른 화면이 열린다. 마친 뒤에는 결과만 보인다."""
    import diag as d
    if g.user["need_diag"] == 2:                               # 기본 설문이 먼저다
        return redirect(url_for("study.basic"))
    if not g.user["need_diag"]:
        done = d.load(g.user["id"])
        return render_template("study/diag.html", done=done) if done and not done["onsite"] else redirect(url_for("student.home"))
    if request.method == "POST" and request.form.get("onsite") == "1":           # 현장 강의에서 종이로 냈다
        d.save_onsite(g.user["id"])
        audit("diag_onsite", f"user:{g.user['id']}")
        return redirect(url_for("student.home"))
    if request.method == "GET" and not request.args.get("form"):
        return render_template("study/diag.html", done=None, ask=True)
    ans, miss = d.read_form(request.form)
    if request.method == "POST" and not miss:
        d.save(g.user["id"], ans)
        audit("diag_done", f"user:{g.user['id']}")
        return redirect(url_for("study.diag"))
    return render_template("study/diag.html", done=None, d=d, ans=ans, miss=miss if request.method == "POST" else []), (400 if request.method == "POST" else 200)
