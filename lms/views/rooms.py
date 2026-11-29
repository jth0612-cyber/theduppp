"""소도시 명상: 일본 소도시의 세 곳(눈 내리는 노천탕, 바닷가 작은 역, 비 오는 골목 찻집)에
학생들이 모여 각자 집중 타이머를 돌린다. 실시간 연결 없이 25초마다 '여기 있어요' 신호를 보내 서로를 본다.
집중 시간은 서버가 잰 시간(focus_since)을 넘겨 인정하지 않는다."""
from datetime import date, datetime, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from db import execute, get_db, query
from security import (audit, member_required, role_caption, shown_name, student_required, staff_required)
from wordfilter import bad_word

bp = Blueprint("rooms", __name__)

# key: (이름, 지역 느낌 한 줄, 남기는 글 이름, 남기는 글 안내, 소리)
PLACES = {
    "sento": ("노천탕", "탕 자리 8개, 화롯가 오두막 3채, 화롯가 칠판, 돌탑 마당", "휴게소 칠판", "몸 녹이고 나가며 한 줄 남기기", "water"),
    "eki": ("바닷가 역", "승강장 의자, 3분마다 지나가는 열차, 역 노트, 돌탑", "역 노트", "기차를 기다리며 노트에 한 줄", "waves"),
    "kissa": ("골목 찻집", "창가와 바 자리, 다다미방, 늘 비 오는 저녁, 돌탑", "냅킨 메모", "냅킨에 적어 두고 가기", "rain"),
}
# 장소 카드의 여행 포스터: 세로 일본어 이름, 영어 이름
POSTER = {"sento": ("露天風呂", "OPEN-AIR BATH"), "eki": ("汐見浜駅", "SEASIDE STATION"),
          "kissa": ("喫茶 雨音", "ALLEY CAFÉ")}
ENTER_TEXT = {"sento": "온천에 들어가기", "eki": "역으로 올라가기", "kissa": "찻집 문 열기"}
# 노천탕 화롯가 방석 번호 (화롯가 오두막 3채 × 방석 4장, 탕 자리 8개 다음)
SENTO_HEARTH = set(range(8, 20))
# 3D 장소 안 판(칠판·역 노트)에 학생 글을 띄우는 곳
#  chat : 정해진 자리에 앉은 학생만 짧게 쓰는 칠판 (노천탕 화롯가 방석 8~19번, 찻집 다다미 8~13번)
#  notes: 그 장소에 남기는 글(하루 5줄)을 판에 보여 준다
BOARDS = {"sento": {"kind": "chat", "seats": SENTO_HEARTH, "max": 40, "need": "화롯가 방석에 앉은 사람만 칠판에 작성할 수 있어요."},
          "kissa": {"kind": "chat", "seats": set(range(8, 14)), "max": 40, "need": "다다미방 보라색 방석에 앉은 사람만 메모판에 작성할 수 있어요."},
          "eki": {"kind": "notes", "max": 40}}
BOARD_LINES = 5
CHAT_GAP_SECONDS = 4
CHAT_DAY_MAX = 60
PRESENT_SECONDS = 70          # 이 시간 안에 신호가 있으면 '여기 있음'
PLAN_CHOICES = (15, 40, 80, 100)
PLAN_DEFAULT = 40
# 3D 장소 (나머지는 그림 버전)
PLACES_3D = set(PLACES)
ACTS = {"splash", "coffee", "page", "bow", "hi", "jump"}   # 친구 화면에도 보여 주는 동작
POSES = {"stand", "walk", "sit", "gassho", "bow", "breathe"}
AVATAR_COLORS = ["#e8805c", "#e6a23c", "#7cb87a", "#5fa3c9", "#9b86d1", "#d97aa0", "#8c7a6b", "#4f9e94"]


def _place_or_404(place):
    if place not in PLACES:
        abort(404)
    return PLACES[place]


def _members(place):
    return query(f"""SELECT u.id, u.nickname, u.role, u.display_name, u.avatar_color, p.status, p.focus_since, p.plan_min,
                            p.px, p.pz, p.ry, p.pose, p.seat, p.act, p.act_seq,
                            (SELECT COALESCE(SUM(minutes), 0) FROM focus_logs f
                             WHERE f.user_id = u.id AND date(f.ended_at) = date('now', 'localtime')) AS today
                     FROM room_presence p JOIN users u ON u.id = p.user_id
                     WHERE p.place = ? AND p.last_seen >= datetime('now', 'localtime', '-{PRESENT_SECONDS} seconds')
                     ORDER BY p.status = 'focus' DESC, today DESC, u.nickname""", (place,))


def _counts():
    rows = query(f"""SELECT place, COUNT(*) AS n, SUM(status = 'focus') AS focus FROM room_presence
                     WHERE last_seen >= datetime('now', 'localtime', '-{PRESENT_SECONDS} seconds') GROUP BY place""")
    return {r["place"]: r for r in rows}


def _my_today(user_id):
    return query("""SELECT COALESCE(SUM(minutes), 0) AS m FROM focus_logs
                    WHERE user_id = ? AND date(ended_at) = date('now', 'localtime')""", (user_id,), one=True)["m"]


def _left_sec(since, plan_min):
    """집중 남은 초 (친구 머리 위 타이머용)."""
    if not since:
        return None
    return max(0, int(plan_min * 60 - (datetime.now() - datetime.fromisoformat(since)).total_seconds()))


def _elapsed_min(since):
    if not since:
        return 0
    return int((datetime.now() - datetime.fromisoformat(since)).total_seconds() // 60)


def _member_json(m, me, king=None):
    return {"id": m["id"], "nick": shown_name(m), "cap": role_caption(m), "me": m["id"] == me, "status": m["status"],
            "king": m["id"] == king, "act": m["act"], "act_seq": m["act_seq"],
            "charm": None,
            "elapsed": _elapsed_min(m["focus_since"]) if m["status"] == "focus" else 0,
            "left": _left_sec(m["focus_since"], m["plan_min"]) if m["status"] == "focus" else None,
            "plan": m["plan_min"], "today": m["today"],
            "x": round(m["px"], 2), "z": round(m["pz"], 2), "ry": round(m["ry"], 2), "pose": m["pose"],
            "seat": m["seat"], "color": m["avatar_color"] or AVATAR_COLORS[m["id"] % len(AVATAR_COLORS)]}


def _pos_args():
    """브라우저가 보낸 위치·자세. 이상한 값은 버린다."""
    def num(name, lo, hi):
        v = request.form.get(name, type=float)
        return None if v is None or v != v else max(lo, min(hi, v))
    pose = request.form.get("pose")
    seat = request.form.get("seat", type=int)
    return num("x", -40, 40), num("z", -40, 40), num("ry", -7, 7), pose if pose in POSES else None, \
        seat if seat is not None and 0 <= seat < 200 else None


# ---------- 터줏대감 순위 (장소별 집중 시간) ----------
PERIODS = {"week": "이번 주", "month": "이번 달", "all": "전체"}


def _since(period):
    today = date.today()
    if period == "week":
        return (today - timedelta(days=today.weekday())).isoformat()
    if period == "month":
        return today.replace(day=1).isoformat()
    return "0000"


def _ranking(place, since, ids=None, limit=10):
    """장소에서 since 이후 집중한 시간이 많은 학생 순. ids 를 주면 그 학생들만(팔로잉 순위)."""
    extra, args = "", [place, since]
    if ids is not None:
        ids = list(ids) or [0]
        extra = f" AND u.id IN ({','.join('?' * len(ids))})"
        args += ids
    rows = query(f"""SELECT u.id, u.nickname, u.avatar_color, SUM(f.minutes) AS m, MIN(f.ended_at) AS first
                     FROM focus_logs f JOIN users u ON u.id = f.user_id
                     WHERE f.place = ? AND f.ended_at >= ? AND u.role = 'student' AND u.disabled = 0{extra}
                     GROUP BY u.id ORDER BY m DESC, first LIMIT ?""", args + [limit])
    return [dict(r, rank=i + 1) for i, r in enumerate(rows)]


CAIRN_SPOTS = 6             # 한 장소에 세우는 돌탑 수: 내 것 하나와 높이 쌓은 순으로 다섯
CAIRN_MAX = 10              # 10단까지. 열한 번째 돌을 올리면 무너진다


def _cairn_mine(place, uid):
    """내 돌탑: 지금 단 수, 손에 든 돌(이번 주 이 장소에서 끝낸 집중 수에서 이미 올린 돌을 뺀 것), 무너진 횟수."""
    week = _since("week")
    row = query("SELECT * FROM cairns WHERE user_id = ? AND place = ?", (uid, place), one=True)
    fresh = row is not None and row["week"] == week          # 월요일이 지나면 새로 쌓는다
    earned = query("SELECT COUNT(*) AS n FROM focus_logs WHERE user_id = ? AND place = ? AND ended_at >= ?", (uid, place, week), one=True)["n"]
    used = row["used"] if fresh else 0
    return {"name": "", "n": row["height"] if fresh else 0, "hand": max(0, earned - used), "falls": row["falls"] if row else 0, "me": True}


def _cairns(place, uid):
    """돌탑 마당에 보이는 돌탑: 내 것이 맨 앞, 그 뒤로 이번 주에 높이 쌓은 순. 방금 무너진 돌탑은 0단이어도 잠깐 보인다."""
    rows = query("""SELECT u.id, u.nickname, c.height, c.falls FROM cairns c JOIN users u ON u.id = c.user_id
                    WHERE c.place = ? AND c.week = ? AND c.user_id != ? AND u.disabled = 0
                      AND (c.height > 0 OR c.fell_at >= datetime('now', 'localtime', '-30 seconds'))
                    ORDER BY c.height DESC, c.fell_at DESC LIMIT ?""", (place, _since("week"), uid, CAIRN_SPOTS - 1))
    return [_cairn_mine(place, uid)] + [{"id": r["id"], "name": r["nickname"] or "", "n": r["height"], "falls": r["falls"]} for r in rows]


def _my_rank(place, since, uid):
    mine = query("SELECT COALESCE(SUM(minutes), 0) AS m FROM focus_logs WHERE place = ? AND ended_at >= ? AND user_id = ?",
                 (place, since, uid), one=True)["m"]
    if not mine:
        return {"m": 0, "rank": None}
    ahead = query("""SELECT COUNT(*) AS n FROM (SELECT f.user_id FROM focus_logs f JOIN users u ON u.id = f.user_id
                     WHERE f.place = ? AND f.ended_at >= ? AND u.role = 'student' AND u.disabled = 0
                     GROUP BY f.user_id HAVING SUM(f.minutes) > ?)""", (place, since, mine), one=True)["n"]
    return {"m": mine, "rank": ahead + 1}


def _king(place):
    """이번 주 이 장소의 터줏대감(1위) user id."""
    top = _ranking(place, _since("week"), limit=1)
    return top[0]["id"] if top else None


@bp.app_template_filter("avatar_cls")
def avatar_cls(color):
    return f"sw-{AVATAR_COLORS.index(color) if color in AVATAR_COLORS else 6}"


@bp.app_template_filter("hm")
def hm(minutes):
    minutes = int(minutes or 0)
    if minutes < 60:
        return f"{minutes}분"
    h, m = divmod(minutes, 60)
    return f"{h}시간 {m}분" if m else f"{h}시간"


# ---------- 학생 ----------

@bp.route("/s/rooms")
@member_required
def rooms():
    today = date.today()
    monday = (today - timedelta(days=today.weekday())).isoformat()
    week = query("SELECT COALESCE(SUM(minutes), 0) AS m FROM focus_logs WHERE user_id = ? AND ended_at >= ?",
                 (g.user["id"], monday), one=True)["m"]
    kings = {p: (_ranking(p, _since("week"), limit=1) or [None])[0] for p in PLACES}
    # 지난 기록: 이번 주 포함 4주를 주(월~일)별 합계로. 리포트의 '4주'와 같은 기간
    start = today - timedelta(days=today.weekday() + 21)
    sums = {r["d"]: r["m"] for r in query("""SELECT date(ended_at) AS d, SUM(minutes) AS m FROM focus_logs
                                             WHERE user_id = ? AND ended_at >= ? GROUP BY d""", (g.user["id"], start.isoformat()))}
    weeks = []
    for i in range(4):
        mon = start + timedelta(days=7 * i)
        days = [(mon + timedelta(days=k)).isoformat() for k in range(7)]
        weeks.append({"label": "이번 주" if i == 3 else f"{mon.month:02d}.{mon.day:02d}~", "m": sum(sums.get(d, 0) for d in days)})
    return render_template("rooms/index.html", places=PLACES, counts=_counts(),
                           today=_my_today(g.user["id"]), week=week, weeks=weeks[::-1], kings=kings, poster=POSTER)


@bp.route("/s/rooms/<place>")
@member_required
def room(place):
    info = _place_or_404(place)
    # 들어오면 바로 '여기 있음'. 다른 장소에 있었다면 옮긴다(집중 중이던 시간은 버리지 않도록 화면에서 먼저 끝내게 한다)
    execute("""INSERT INTO room_presence (user_id, place, status) VALUES (?, ?, 'rest')
               ON CONFLICT(user_id) DO UPDATE SET place = excluded.place,
               status = CASE WHEN room_presence.place = excluded.place THEN room_presence.status ELSE 'rest' END,
               focus_since = CASE WHEN room_presence.place = excluded.place THEN room_presence.focus_since END,
               last_seen = datetime('now', 'localtime')""", (g.user["id"], place))
    me = query("SELECT * FROM room_presence WHERE user_id = ?", (g.user["id"],), one=True)
    tpl = "rooms/room3d.html" if place in PLACES_3D and request.args.get("flat") != "1" else "rooms/room.html"
    my_color = query("SELECT avatar_color FROM users WHERE id = ?", (g.user["id"],), one=True)["avatar_color"]
    king = _king(place)
    return render_template(tpl, key=place, info=info, places=PLACES, me=me, colors=AVATAR_COLORS,
                           my_color=my_color or AVATAR_COLORS[g.user["id"] % len(AVATAR_COLORS)],
                           elapsed=_elapsed_min(me["focus_since"]) if me["status"] == "focus" else 0,
                           members=[_member_json(m, g.user["id"], king) for m in _members(place)],
                           rank=_ranking(place, _since("week"), limit=5), my_rank=_my_rank(place, _since("week"), g.user["id"]),
                           today=_my_today(g.user["id"]), plans=PLAN_CHOICES, plan_default=PLAN_DEFAULT,
                           enter_text=ENTER_TEXT.get(place, "들어가기"),
                           board_on=place in BOARDS, cairns=_cairns(place, g.user["id"]))


@bp.route("/s/rooms/rank")
@member_required
def rank():
    place = request.args.get("place", "sento")
    _place_or_404(place)
    period = request.args.get("period", "week")
    period = period if period in PERIODS else "week"
    uid = g.user["id"]
    since = _since(period)
    rows = _ranking(place, since, limit=30)
    return render_template("rooms/rank.html", places=PLACES, place=place, period=period,
                           periods=PERIODS, rows=rows, me=uid, my_rank=_my_rank(place, since, uid))


@bp.route("/s/rooms/<place>/beat", methods=["POST"])
@member_required
def beat(place):
    _place_or_404(place)
    action = request.form.get("action", "")
    uid = g.user["id"]
    db = get_db()
    if action == "start":
        import progress
        progress.timer_stop(uid)                       # 내 공부 화면에서 재던 시간은 여기까지 기록
        plan = request.form.get("plan", type=int)
        plan = plan if plan in PLAN_CHOICES else PLAN_DEFAULT
        db.execute("""INSERT INTO room_presence (user_id, place, status, focus_since, plan_min)
                      VALUES (?, ?, 'focus', datetime('now', 'localtime'), ?)
                      ON CONFLICT(user_id) DO UPDATE SET place = excluded.place, status = 'focus',
                      focus_since = excluded.focus_since, plan_min = excluded.plan_min,
                      last_seen = datetime('now', 'localtime')""", (uid, place, plan))
    elif action == "leave":
        db.execute("DELETE FROM room_presence WHERE user_id = ?", (uid,))
    else:
        db.execute("""INSERT INTO room_presence (user_id, place) VALUES (?, ?)
                      ON CONFLICT(user_id) DO UPDATE SET place = excluded.place,
                      last_seen = datetime('now', 'localtime')""", (uid, place))
    x, z, ry, pose, seat = _pos_args()
    if x is not None and z is not None and action != "leave":
        db.execute("UPDATE room_presence SET px = ?, pz = ?, ry = COALESCE(?, ry), pose = COALESCE(?, pose), seat = ? "
                   "WHERE user_id = ?", (x, z, ry, pose, seat, uid))
    act = request.form.get("act", "")
    if act in ACTS and action != "leave":
        db.execute("UPDATE room_presence SET act = ?, act_seq = act_seq + 1 WHERE user_id = ?", (act, uid))
    color = request.form.get("color")
    if color in AVATAR_COLORS:
        db.execute("UPDATE users SET avatar_color = ? WHERE id = ?", (color, uid))
    db.commit()
    king = _king(place)
    return jsonify(members=[_member_json(m, uid, king) for m in _members(place)], today=_my_today(uid),
                   board=_board(place), cairns=_cairns(place, uid))


@bp.route("/s/rooms/<place>/stone", methods=["POST"])
@member_required
def stone(place):
    """손에 든 돌 하나를 내 돌탑에 올린다. 10단에서 하나 더 올리면 무너져 0단이 된다 (같은 방의 모두에게 보인다)."""
    _place_or_404(place)
    uid, week = g.user["id"], _since("week")
    mine = _cairn_mine(place, uid)
    if mine["hand"] <= 0:
        return jsonify(ok=False, error="올릴 돌이 없어요. 여기서 5분 넘게 집중을 끝내면 돌이 하나 생겨요.", cairns=_cairns(place, uid))
    fell = mine["n"] >= CAIRN_MAX
    db = get_db()
    db.execute("INSERT OR IGNORE INTO cairns (user_id, place, week) VALUES (?, ?, ?)", (uid, place, week))
    db.execute("UPDATE cairns SET height = 0, used = 0 WHERE user_id = ? AND place = ? AND week != ?", (uid, place, week))
    if fell:
        db.execute("""UPDATE cairns SET week = ?, height = 0, used = used + 1, falls = falls + 1, fell_at = datetime('now', 'localtime')
                      WHERE user_id = ? AND place = ?""", (week, uid, place))
    else:
        db.execute("UPDATE cairns SET week = ?, height = height + 1, used = used + 1 WHERE user_id = ? AND place = ?", (week, uid, place))
    db.commit()
    return jsonify(ok=True, fell=fell, cairns=_cairns(place, uid))


@bp.route("/s/rooms/<place>/done", methods=["POST"])
@member_required
def done(place):
    """집중 끝(타이머 완료 또는 중간에 멈춤). 서버가 잰 시간까지만 기록한다."""
    _place_or_404(place)
    uid = g.user["id"]
    me = query("SELECT * FROM room_presence WHERE user_id = ? AND place = ?", (uid, place), one=True)
    if me is None or me["status"] != "focus":
        return jsonify(ok=False, minutes=0, today=_my_today(uid))
    asked = request.form.get("minutes", type=int) or 0
    minutes = max(0, min(asked, _elapsed_min(me["focus_since"]), me["plan_min"]))
    execute("UPDATE room_presence SET status = 'rest', focus_since = NULL, last_seen = datetime('now', 'localtime') "
            "WHERE user_id = ?", (uid,))
    if minutes >= 5:
        execute("INSERT INTO focus_logs (user_id, place, minutes) VALUES (?, ?, ?)", (uid, place, minutes))
    return jsonify(ok=True, minutes=minutes, today=_my_today(uid), cairns=_cairns(place, uid), stone=minutes >= 5)


HEARTH_PER_HUT = 4


def _board_of_seat(place, seat):
    """노천탕은 화롯가 오두막마다 칠판이 따로: 방석 번호로 오두막을 찾는다."""
    if place == "sento" and seat in SENTO_HEARTH:
        return sorted(SENTO_HEARTH).index(seat) // HEARTH_PER_HUT
    return 0


def _board(place):
    """장소 안 판에 띄울 최근 글 (오래된 것부터). 노천탕은 오두막별 {번호: 글 목록}."""
    b = BOARDS.get(place)
    if b is None:
        return None
    if place == "sento":
        huts = len(SENTO_HEARTH) // HEARTH_PER_HUT
        return {str(i): _board_lines(place, i) for i in range(huts)}
    return _board_lines(place, 0)


def _board_lines(place, board_no):
    b = BOARDS[place]
    uid, sid = g.user["id"], g.user["student_id"] or 0
    # 내가 신고한 글과 내가 차단한 학생의 글은 내 화면에 나오지 않는다
    mine = """AND NOT EXISTS (SELECT 1 FROM room_reports r WHERE r.kind = '{k}' AND r.item_id = {a}.id AND r.user_id = ?)
              AND NOT EXISTS (SELECT 1 FROM question_blocks qb WHERE qb.student_id = ? AND qb.blocked_id = u.student_id)"""
    if b["kind"] == "chat":
        rows = query(f"""SELECT c.id, c.body, c.user_id, u.student_id, u.nickname, u.role, u.display_name FROM room_chat c JOIN users u ON u.id = c.user_id
                        WHERE c.place = ? AND c.board = ? AND date(c.created_at) = date('now', 'localtime') {mine.format(k='chat', a='c')}
                        ORDER BY c.id DESC LIMIT ?""", (place, board_no, uid, sid, BOARD_LINES))
    else:
        rows = query(f"""SELECT n.id, n.body, n.user_id, u.student_id, u.nickname, u.role, u.display_name FROM room_notes n JOIN users u ON u.id = n.user_id
                        WHERE n.place = ? {mine.format(k='note', a='n')} ORDER BY n.created_at DESC, n.id DESC LIMIT ?""", (place, uid, sid, BOARD_LINES))
    return [{"id": r["id"], "mine": r["user_id"] == uid, "student": bool(r["student_id"]), "nick": ((role_caption(r) + " ") if role_caption(r) else "") + shown_name(r), "body": r["body"]}
            for r in reversed(rows)]


@bp.route("/s/rooms/<place>/write", methods=["POST"])
@member_required
def write(place):
    """3D 화면 안에서 판에 한 줄 쓰기."""
    _place_or_404(place)
    b = BOARDS.get(place)
    if b is None:
        abort(404)
    uid = g.user["id"]
    body = " ".join(request.form.get("body", "").split())[:b["max"]]

    def fail(msg):
        return jsonify(ok=False, error=msg, board=_board(place))
    if not body:
        return fail("한 줄을 적어 주세요.")
    if bad_word(body):
        return fail("사용할 수 없는 말이 들어 있어요.")
    if b["kind"] == "chat":
        me = query(f"""SELECT seat FROM room_presence WHERE user_id = ? AND place = ?
                       AND last_seen >= datetime('now', 'localtime', '-{PRESENT_SECONDS} seconds')""", (uid, place), one=True)
        if me is None or me["seat"] not in b["seats"]:
            return fail(b["need"])
        last = query("SELECT created_at FROM room_chat WHERE user_id = ? ORDER BY id DESC LIMIT 1", (uid,), one=True)
        if last and (datetime.now() - datetime.fromisoformat(last["created_at"])).total_seconds() < CHAT_GAP_SECONDS:
            return fail("너무 빨라요. 잠시 뒤에 작성해 주세요.")
        if query("""SELECT COUNT(*) AS n FROM room_chat WHERE user_id = ?
                    AND date(created_at) = date('now', 'localtime')""", (uid,), one=True)["n"] >= CHAT_DAY_MAX:
            return fail("하루 다섯 줄 제한을 모두 사용했어요.")
        execute("INSERT INTO room_chat (place, user_id, body, board) VALUES (?, ?, ?, ?)",
                (place, uid, body, _board_of_seat(place, me["seat"])))
    else:
        if query("""SELECT COUNT(*) AS n FROM room_notes WHERE user_id = ?
                    AND created_at >= datetime('now', 'localtime', '-1 day')""", (uid,), one=True)["n"] >= 5:
            return fail("하루에 다섯 줄까지 남길 수 있어요.")
        execute("INSERT INTO room_notes (place, user_id, body) VALUES (?, ?, ?)", (place, uid, body))
    return jsonify(ok=True, board=_board(place))


@bp.route("/s/rooms/<place>/board")
@member_required
def board_page(place):
    """판에 남은 글을 목록으로 (3D 화면의 판은 그림이라 누를 수 없다). 여기서 신고하고 차단한다."""
    info = _place_or_404(place)
    b = BOARDS.get(place) or abort(404)
    lines = _board(place)
    lines = [x for v in lines.values() for x in v] if isinstance(lines, dict) else lines
    return render_template("rooms/board.html", place=place, info=info, kind=b["kind"], lines=lines[::-1])


@bp.route("/s/rooms/<place>/report", methods=["POST"])
@member_required
def board_report(place):
    """판의 글을 신고(action=report)하거나 쓴 학생을 차단(action=block)한다."""
    _place_or_404(place)
    b = BOARDS.get(place) or abort(404)
    table = "room_chat" if b["kind"] == "chat" else "room_notes"
    row = query(f"SELECT t.id, t.body, t.user_id, u.student_id FROM {table} t JOIN users u ON u.id = t.user_id WHERE t.id = ? AND t.place = ?",
                (request.form.get("id", type=int), place), one=True) or abort(404)
    if row["user_id"] == g.user["id"]:
        abort(400)
    if request.form.get("action") == "block":
        if not (g.user["student_id"] and row["student_id"]):
            abort(400)
        execute("INSERT OR IGNORE INTO question_blocks (student_id, blocked_id) VALUES (?, ?)", (g.user["student_id"], row["student_id"]))
        flash("차단했어요. 이 학생의 글은 보이지 않아요. 계정 화면에서 풀 수 있어요.", "ok")
    else:
        execute("INSERT OR IGNORE INTO room_reports (kind, item_id, user_id) VALUES (?, ?, ?)", (b["kind"], row["id"], g.user["id"]))
        audit("room_report", f"{b['kind']}:{row['id']}")
        from views.pwa import notify_staff
        notify_staff("공부방 글 신고", row["body"][:40], url_for("rooms.t_rooms"))
        flash("신고했어요. 선생님과 조교가 확인해요. 이 글은 이제 보이지 않아요.", "ok")
    return redirect(url_for("rooms.board_page", place=place))


@bp.route("/t/rooms")
@staff_required
def t_rooms():
    now = {}
    for p in PLACES:
        now[p] = _members(p)
    week = query("""SELECT s.id AS sid, s.name, s.student_no, c.name AS class_name, SUM(f.minutes) AS m, COUNT(*) AS n
                    FROM focus_logs f JOIN users u ON u.id = f.user_id JOIN students s ON s.id = u.student_id
                    JOIN classes c ON c.id = s.class_id
                    WHERE f.ended_at >= date('now', 'localtime', '-6 days')
                    GROUP BY s.id ORDER BY m DESC LIMIT 100""")
    notes = query("""SELECT n.*, u.nickname, u.role, u.display_name, s.name,
                            (SELECT COUNT(*) FROM room_reports r WHERE r.kind = 'note' AND r.item_id = n.id) AS n_reports
                     FROM room_notes n JOIN users u ON u.id = n.user_id
                     LEFT JOIN students s ON s.id = u.student_id ORDER BY n.created_at DESC LIMIT 60""")
    chat = query("""SELECT c.*, u.nickname, u.role, u.display_name, s.name,
                           (SELECT COUNT(*) FROM room_reports r WHERE r.kind = 'chat' AND r.item_id = c.id) AS n_reports
                    FROM room_chat c JOIN users u ON u.id = c.user_id
                    LEFT JOIN students s ON s.id = u.student_id ORDER BY c.id DESC LIMIT 60""")
    return render_template("rooms/t_rooms.html", places=PLACES, now=now, week=week, notes=notes, chat=chat)


@bp.route("/t/rooms/chat/<int:cid>/delete", methods=["POST"])
@staff_required
def t_chat_delete(cid):
    execute("DELETE FROM room_chat WHERE id = ?", (cid,))
    audit("room_chat_delete", f"chat:{cid}")
    flash("칠판 글을 삭제했어요.", "ok")
    return redirect(url_for("rooms.t_rooms"))


@bp.route("/t/rooms/notes/<int:nid>/delete", methods=["POST"])
@staff_required
def t_note_delete(nid):
    execute("DELETE FROM room_notes WHERE id = ?", (nid,))
    audit("room_note_deleted", f"note:{nid}")
    flash("글을 삭제했어요.", "ok")
    return redirect(url_for("rooms.t_rooms"))
