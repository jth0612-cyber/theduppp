"""학생 Quiz 두 갈래.
- 수능 영단어: 오늘의 20단어(카드 + 단어 퀴즈: 뜻, 단어, 듣기, O/X, 철자), 조합 맞추기, O/X 스피드, 복습.
- 통과 Quiz: 단원별 5문제, 전 범위 퀴즈 10문제(4지선다, 분류, 순서, 빈칸, 계산), O/X 스피드, 샤가프 법칙, 염기 조합 맞추기(DNA, RNA).
문제와 정답은 서버에서 만들어 game_rounds 에 저장하고, 채점도 서버에서만 한다."""
import json
from datetime import datetime, timedelta

from flask import Blueprint, abort, g, jsonify, render_template, request, url_for

import quiz
import sci_games
import vocab
from db import execute, query
from security import student_required

bp = Blueprint("games", __name__, url_prefix="/s/games")

ROUND_TTL = timedelta(minutes=20)
DNA_LEVELS = {1: 8, 2: 12, 3: 16}
DNA_TIME_LIMIT = 90  # 초


def _now():
    return datetime.now()


def _new_round(game, payload, answer, topic=""):
    rid = execute("""INSERT INTO game_rounds (user_id, game, topic, payload, answer, started_at)
                     VALUES (?, ?, ?, ?, ?, ?)""",
                  (g.user["id"], game, topic, json.dumps(payload, ensure_ascii=False),
                   json.dumps(answer, ensure_ascii=False), _now().isoformat(timespec="seconds")))
    return rid


def _open_round(rid, game):
    r = query("SELECT * FROM game_rounds WHERE id = ? AND user_id = ? AND game = ?",
              (rid, g.user["id"], game), one=True)
    if r is None:
        abort(404)
    if r["finished_at"] is not None:
        abort(409)
    started = datetime.fromisoformat(r["started_at"])
    if game == "vocab" and started.date() == _now().date():
        return r                                   # 오늘의 20단어는 그날 안에는 이어서 풀 수 있다
    if started + ROUND_TTL < _now():
        abort(410)
    return r


STEP_CAP = 180      # 답 사이 간격이 이보다 길면 쉬다 온 것으로 보고 3분만 센다


def _touch(rid):
    """공부 시간 기록: 직전 답(없으면 시작)부터 지금까지, 최대 3분."""
    r = query("SELECT started_at, last_at FROM game_rounds WHERE id = ?", (rid,), one=True)
    now = _now()
    gap = (now - datetime.fromisoformat(r["last_at"] or r["started_at"])).total_seconds()
    execute("UPDATE game_rounds SET last_at = ?, active_sec = active_sec + ? WHERE id = ?",
            (now.isoformat(timespec="seconds"), int(max(0, min(gap, STEP_CAP))), rid))


def _finish(rid, score, total):
    _touch(rid)
    execute("UPDATE game_rounds SET score = ?, total = ?, finished_at = ? WHERE id = ?",
            (score, total, _now().isoformat(timespec="seconds"), rid))


def _json_body():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        abort(400)
    return data


def _best():
    return {r["game"] + ":" + r["topic"]: r for r in query(
        """SELECT game, topic, MAX(score * 100 / total) AS best, MAX(score) AS top, COUNT(*) AS plays FROM game_rounds
           WHERE user_id = ? AND finished_at IS NOT NULL AND total > 0 GROUP BY game, topic""", (g.user["id"],))}


@bp.route("/")
@student_required
def hub():
    """수능 영단어"""
    day, _ = vocab.today_set(g.user["id"])
    return render_template("student/games/vocab_hub.html", best=_best(), v=vocab.stats(g.user["id"]), prog=_vocab_progress(day))


@bp.route("/sci")
@student_required
def sci_hub():
    """통과 Quiz: TOPIC 01~34, TOPIC 아래에 딸린 게임."""
    from flask import url_for
    games = {"07": [], "10": [], "19": [], "23": [], "24": []}
    for key, info in sci_games.GAMES.items():
        games[info["topic"]].append((info["title"], url_for("games.play", game=key), "play_" + key + ":"))
    games["10"] += [("샤가프 법칙", url_for("games.chargaff"), "chargaff:"), ("염기 조합 맞추기", url_for("games.dna"), "dna:dna")]
    games["19"] += [("전사: DNA → RNA", url_for("games.dna", mode="rna"), "dna:rna")]
    topics = [(k, v[0], games.get(k, [])) for k, v in quiz.TOPICS.items()]
    return render_template("student/games/sci_hub.html", best=_best(), topics=topics)


def game_board(game, topic=None, pct=False):
    """시작 화면의 세 칸: 내 최고 기록, 반 1등, 내 순위. 같은 반 학생끼리, 끝낸 판만 센다.
    pct 면 맞힌 비율(%)로 견준다(판마다 문항 수가 다른 게임). 내 기록이 없으면 mine 이 None."""
    val = "MAX(r.score * 100 / r.total)" if pct else "MAX(r.score)"
    rows = query(f"""SELECT r.user_id, {val} AS v FROM game_rounds r JOIN users u ON u.id = r.user_id
                      JOIN students s ON s.id = u.student_id
                      WHERE s.class_id = (SELECT class_id FROM students WHERE id = ?) AND r.game = ? AND (? IS NULL OR r.topic = ?)
                        AND r.finished_at IS NOT NULL AND r.total > 0 GROUP BY r.user_id""",
                 (g.user["student_id"], game, topic, topic))
    by = {r["user_id"]: r["v"] for r in rows if r["v"] is not None}
    mine = by.get(g.user["id"])
    return {"mine": mine, "top": max(by.values()) if by else None, "n": len(by),
            "rank": 1 + sum(1 for v in by.values() if v > mine) if mine is not None else None}


DAILY_N = 5


def daily_plan():
    """홈 첫 카드의 취약 단원 복습. 오늘 풀 TOPIC 하나를 고른다.
    1) 사흘 넘게 전에 복습했고 그 뒤로 다시 풀지 않은 TOPIC 이 있으면 그것부터 (다시 확인)
    2) 없으면 최근 시험에서 점수가 가장 낮은 단원에 해당하는 TOPIC
    3) 시험 기록이 없으면 아직 풀어 보지 않은 첫 TOPIC
    오늘 이미 한 판을 끝냈으면 done 이 참이다."""
    uid = g.user["id"]
    done = query("""SELECT 1 FROM game_rounds WHERE user_id = ? AND game = 'daily' AND finished_at IS NOT NULL
                    AND date(finished_at) = date('now', 'localtime')""", (uid,), one=True) is not None
    due = query("""SELECT topic, MAX(finished_at) AS last FROM game_rounds WHERE user_id = ? AND game = 'daily' AND finished_at IS NOT NULL
                   GROUP BY topic HAVING date(last) <= date('now', 'localtime', '-3 days') ORDER BY last LIMIT 1""", (uid,), one=True)
    if due and due["topic"] in quiz.TOPICS:
        return {"topic": due["topic"], "title": quiz.TOPICS[due["topic"]][0], "why": "사흘 전에 복습한 단원", "done": done}
    from views.care import topic_for_unit, unit_scores
    for u in unit_scores(g.user["student_id"]):
        t = topic_for_unit(u["unit"])
        if t and t["code"] in quiz.TOPICS:
            return {"topic": t["code"], "title": t["title"], "why": "최근 시험에서 약한 단원", "done": done}
    seen = {r["topic"] for r in query("SELECT DISTINCT topic FROM game_rounds WHERE user_id = ? AND game IN ('quiz', 'daily')", (uid,))}
    code = next((c for c in quiz.TOPICS if c not in seen), next(iter(quiz.TOPICS)))
    return {"topic": code, "title": quiz.TOPICS[code][0], "why": "아직 안 풀어 본 TOPIC", "done": done}


@bp.route("/daily")
@student_required
def daily():
    p = daily_plan()
    return render_template("student/games/mc.html", game="daily", title="취약 단원 복습", parent="sci", topics=None,
                           intro=f"TOPIC {p['topic']} {p['title']}에서 {DAILY_N}문제. {p['why']}이에요.",
                           autostart=request.args.get("go") == "1")      # 홈 카드에서 오면 시작 화면을 건너뛴다


@bp.route("/daily/start", methods=["POST"])
@student_required
def daily_start():
    topic = daily_plan()["topic"]
    items = quiz.bank_quiz(topic, count=DAILY_N, history=_quiz_history(topic))
    rid = _new_round("daily", _public(items), items, topic=topic)
    return jsonify(round_id=rid, questions=_public(items))


@bp.route("/daily/<int:rid>/check", methods=["POST"])
@student_required
def daily_check(rid):
    return _check_mc(_open_round(rid, "daily"))


@bp.route("/daily/<int:rid>/submit", methods=["POST"])
@student_required
def daily_submit(rid):
    return _grade_mc(_open_round(rid, "daily"), "취약 단원 복습")


def last_study():
    """홈 첫 카드: 마지막으로 하던 학습 (최근 14일). 없으면 None 이고 홈은 오늘의 20단어로 보낸다."""
    r = query("""SELECT game, topic, score, total, finished_at, payload, picks FROM game_rounds WHERE user_id = ? AND game != 'daily'
                 AND started_at >= datetime('now', 'localtime', '-14 days') ORDER BY id DESC LIMIT 1""", (g.user["id"],), one=True)
    if r is None:
        return None
    gm, tp = r["game"], r["topic"]
    if gm == "quiz" and tp in quiz.TOPICS:
        title, url = f"TOPIC {tp} {quiz.TOPICS[tp][0]}", url_for("games.quiz", topic=tp)
    elif gm == "dna":
        title, url = ("전사: DNA → RNA" if tp == "rna" else "염기 조합 맞추기"), url_for("games.dna", mode=tp if tp == "rna" else None)
    elif gm in SPEED:
        title, url = SPEED[gm][0], url_for("games.speed", kind=gm)
    elif gm.startswith("play_") and gm[5:] in sci_games.GAMES:
        title, url = sci_games.GAMES[gm[5:]]["title"], url_for("games.play", game=gm[5:])
    else:
        title, url = {"chargaff": ("샤가프 법칙", url_for("games.chargaff")), "mixed": ("전 범위 퀴즈", url_for("games.mixed")),
                      "vocab_match": ("조합 맞추기", url_for("games.vocab_match")), "vocab_review": ("영단어 복습", url_for("games.vocab_review")),
                      }.get(gm, ("오늘의 20단어 퀴즈", url_for("games.vocab_page") + "#quiz"))
    done = r["finished_at"] is not None and r["total"]
    area = "수능 영단어" if gm.startswith("vocab") else "통과 Quiz"
    if done:
        state = f"지난 기록 {r['score']}/{r['total']}"
    else:                                                      # 풀다 만 판: 몇 번째까지 풀었는지
        try:
            n_all, n_done = len(json.loads(r["payload"] or "[]")), len([p for p in json.loads(r["picks"] or "[]") if p is not None])
        except (ValueError, TypeError):
            n_all = n_done = 0
        state = f"{n_done}/{n_all} 학습 중" if n_all else "학습 중"
    return {"title": title, "url": url, "area": area, "sub": state}


@bp.app_context_processor
def _inject_board():
    return {"game_board": game_board, "last_study": last_study, "daily_plan": daily_plan}


# ---------- 염기 짝 맞추기 ----------

@bp.route("/dna")
@student_required
def dna():
    mode = "rna" if request.args.get("mode") == "rna" else "dna"
    return render_template("student/games/dna.html", levels=DNA_LEVELS, time_limit=DNA_TIME_LIMIT, mode=mode, gb=game_board("dna", mode, pct=True))


@bp.route("/dna/start", methods=["POST"])
@student_required
def dna_start():
    body = _json_body()
    try:
        level = int(body.get("level", 1))
    except (TypeError, ValueError):
        level = 1
    mode = "rna" if body.get("mode") == "rna" else "dna"
    length = DNA_LEVELS.get(level, DNA_LEVELS[1])
    strand, answer = quiz.dna_round(length, mode)
    rid = _new_round("dna", {"strand": strand, "level": level, "mode": mode}, answer, topic=mode)
    return jsonify(round_id=rid, strand=strand, time_limit=DNA_TIME_LIMIT)


@bp.route("/dna/<int:rid>/submit", methods=["POST"])
@student_required
def dna_submit(rid):
    r = _open_round(rid, "dna")
    answer = json.loads(r["answer"])
    guess = str(_json_body().get("answer", "")).upper()[:len(answer)]
    elapsed = (_now() - datetime.fromisoformat(r["started_at"])).total_seconds()
    results = [i < len(guess) and guess[i] == a for i, a in enumerate(answer)]
    correct = sum(results) if elapsed <= DNA_TIME_LIMIT + 5 else 0  # 시간 초과면 0점
    perfect = correct == len(answer)
    level = json.loads(r["payload"])["level"]
    _finish(rid, correct, len(answer))
    return jsonify(correct=correct, total=len(answer), results=results, answer=answer, level=level,
                   perfect=perfect, elapsed=round(elapsed, 1), timeout=elapsed > DNA_TIME_LIMIT + 5)


# ---------- 객관식 공통 (샤가프 / 통합과학 퀴즈) ----------

_PUBLIC_KEYS = ("question", "choices", "kind", "prompt", "sub", "tiles", "n", "tag", "items", "bins", "unit", "say", "lines")
_TEXT_KINDS = ("spell", "num")
_LIST_KINDS = ("sort", "order")


def _public(items):
    return [{k: it[k] for k in _PUBLIC_KEYS if k in it} for it in items]


def _num(text):
    try:
        return float(str(text).replace(",", "").replace(" ", ""))
    except ValueError:
        return None


def _is_right(it, pick):
    kind = it.get("kind")
    if kind == "spell":
        return isinstance(pick, str) and pick.strip().lower() == it["answer_text"]
    if kind == "num":
        v = _num(pick) if isinstance(pick, str) else None
        return v is not None and abs(v - it["answer_num"]) < 1e-6
    if kind in _LIST_KINDS:
        return isinstance(pick, list) and pick == it["answer_list"]
    return isinstance(pick, int) and pick == it["answer_index"]


def _labels(it, pick):
    kind = it.get("kind")
    if kind in _TEXT_KINDS:
        unit = (" " + it["unit"]) if kind == "num" and pick not in (None, -1, "") else ""
        return ((pick + unit) if isinstance(pick, str) and pick else "(미입력)"), it["answer_text"]
    if kind == "sort":                                  # 틀린 항목만 적는다
        ans = it["answer_list"]
        if not isinstance(pick, list):
            return "(미입력)", " / ".join(f"{x}: {it['bins'][b]}" for x, b in zip(it["items"], ans))
        bad = [k for k, b in enumerate(pick) if b != ans[k]]
        if not bad:
            return "모두 맞음", "모두 맞음"
        return (" / ".join(f"{it['items'][k]}: {it['bins'][pick[k]]}" for k in bad),
                " / ".join(f"{it['items'][k]}: {it['bins'][ans[k]]}" for k in bad))
    if kind == "order":
        def seq(p):
            return " → ".join(it["items"][k] for k in p)
        return (seq(pick) if isinstance(pick, list) else "(미입력)"), it["answer_text"]
    mine = it["choices"][pick] if isinstance(pick, int) and 0 <= pick < len(it["choices"]) else "(미선택)"
    return mine, it["choices"][it["answer_index"]]


def _clean_pick(it, pick):
    """보낸 답을 형식에 맞게 다듬는다. 형식이 틀리면 400."""
    kind = it.get("kind")
    if kind in _TEXT_KINDS:
        if not isinstance(pick, str):
            abort(400)
        return pick.strip().lower()[:40]
    if kind in _LIST_KINDS:
        n = len(it["items"])
        hi = len(it["bins"]) if kind == "sort" else n
        if not isinstance(pick, list) or len(pick) != n or not all(isinstance(x, int) and 0 <= x < hi for x in pick):
            abort(400)
        if kind == "order" and len(set(pick)) != n:
            abort(400)
        return pick
    if not isinstance(pick, int):
        abort(400)
    return pick if 0 <= pick < len(it["choices"]) else -1


def _check_mc(r):
    """한 문제 바로 채점. 한 번 고른 답은 바꿀 수 없다(다시 보내면 처음 답을 돌려준다)."""
    items = json.loads(r["answer"])
    body = _json_body()
    i = body.get("i")
    if not isinstance(i, int) or not 0 <= i < len(items):
        abort(400)
    it = items[i]
    pick = _clean_pick(it, body.get("pick"))
    picks = json.loads(r["picks"] or "null") or [None] * len(items)
    if picks[i] is None:
        picks[i] = pick
        execute("UPDATE game_rounds SET picks = ? WHERE id = ?", (json.dumps(picks, ensure_ascii=False), r["id"]))
        _touch(r["id"])
    done = [p for p in picks if p is not None]
    score = sum(1 for k, p in enumerate(picks) if p is not None and _is_right(items[k], p))
    return jsonify(correct=_is_right(it, picks[i]), pick=picks[i], answer_index=it.get("answer_index"),
                   answer_text=it.get("answer_text"), answer_list=it.get("answer_list"),
                   explanation=it["explanation"], answered=len(done), score=score, total=len(items))


def _grade_mc(r, label, after=None):
    items = json.loads(r["answer"])
    stored = json.loads(r["picks"] or "null")
    picks = [(-1 if p is None else p) for p in stored] if stored else _json_body().get("answers")
    if not isinstance(picks, list):
        abort(400)
    results = []
    for i, it in enumerate(items):
        pick = picks[i] if i < len(picks) and isinstance(picks[i], (int, str, list)) else -1
        mine, right = _labels(it, pick)
        results.append({"correct": _is_right(it, pick), "pick": pick, "answer_index": it.get("answer_index"),
                        "mine": mine, "answer": right, "explanation": it["explanation"]})
    score = sum(x["correct"] for x in results)
    _finish(r["id"], score, len(items))
    if after:
        after(items, results)
    return jsonify(score=score, total=len(items), results=results)


@bp.route("/chargaff")
@student_required
def chargaff():
    return render_template("student/games/mc.html", game="chargaff", title="샤가프 법칙", parent="sci",
                           intro="A=T, G=C 규칙으로 염기 수를 구해요. 전사된 RNA 문제까지 5문제예요.", topics=None,
                           board=("chargaff", None, "/5"))


@bp.route("/chargaff/start", methods=["POST"])
@student_required
def chargaff_start():
    items = quiz.chargaff_round()
    rid = _new_round("chargaff", _public(items), items)
    return jsonify(round_id=rid, questions=_public(items), source="generated")


@bp.route("/chargaff/<int:rid>/check", methods=["POST"])
@student_required
def chargaff_check(rid):
    return _check_mc(_open_round(rid, "chargaff"))


@bp.route("/chargaff/<int:rid>/submit", methods=["POST"])
@student_required
def chargaff_submit(rid):
    return _grade_mc(_open_round(rid, "chargaff"), "샤가프 법칙")


@bp.route("/mixed")
@student_required
def mixed():
    return render_template("student/games/mc.html", game="mixed", title="전 범위 퀴즈", parent="sci",
                           intro="모든 TOPIC에서 10문제가 섞여 나와요.", topics=None, board=("mixed", None, "/10"))


@bp.route("/mixed/start", methods=["POST"])
@student_required
def mixed_start():
    items = quiz.mixed_quiz()
    rid = _new_round("mixed", _public(items), items)
    return jsonify(round_id=rid, questions=_public(items))


@bp.route("/mixed/<int:rid>/check", methods=["POST"])
@student_required
def mixed_check(rid):
    return _check_mc(_open_round(rid, "mixed"))


@bp.route("/mixed/<int:rid>/submit", methods=["POST"])
@student_required
def mixed_submit(rid):
    return _grade_mc(_open_round(rid, "mixed"), "전 범위 퀴즈")


# ---------- 스피드 O/X (영단어 · 통과 공통): 60초 동안 많이 맞히기 ----------

SPEED_SECONDS = 60
SPEED = {"vocab_speed": ("영단어 O/X 스피드", "단어와 뜻이 맞으면 O, 틀리면 X를 골라요. 60초 동안 풀어요.", "vocab"),
         "sci_speed": ("O/X 스피드", "개념 문장이 옳으면 O, 틀리면 X를 골라요. 60초 동안 풀어요.", "sci")}


@bp.route("/speed/<kind>")
@student_required
def speed(kind):
    if kind not in SPEED:
        abort(404)
    title, intro, parent = SPEED[kind]
    best = _best().get(kind + ":")
    return render_template("student/games/speed.html", kind=kind, title=title, intro=intro, parent=parent,
                           seconds=SPEED_SECONDS, best=best)


@bp.route("/speed/<kind>/start", methods=["POST"])
@student_required
def speed_start(kind):
    if kind not in SPEED:
        abort(404)
    items = vocab.speed_items(g.user["id"]) if kind == "vocab_speed" else quiz.speed_items()
    rid = _new_round(kind, [], items)
    return jsonify(round_id=rid, seconds=SPEED_SECONDS, items=items)


@bp.route("/speed/<kind>/<int:rid>/submit", methods=["POST"])
@student_required
def speed_submit(kind, rid):
    r = _open_round(rid, kind)
    items = json.loads(r["answer"])
    picks = _json_body().get("picks")
    if not isinstance(picks, list):
        abort(400)
    picks = [p if isinstance(p, bool) else None for p in picks[:len(items)]]
    score = sum(1 for i, p in enumerate(picks) if p is not None and p == items[i]["ok"])
    tried = sum(1 for p in picks if p is not None)
    _touch(rid)
    execute("UPDATE game_rounds SET score = ?, total = ?, finished_at = ? WHERE id = ?",
            (score, max(tried, 1), _now().isoformat(timespec="seconds"), rid))
    if kind == "vocab_speed":
        for i, p in enumerate(picks):
            if p is not None:
                vocab.mark(g.user["id"], items[i]["word"], p == items[i]["ok"])
    best = query("SELECT MAX(score) AS m FROM game_rounds WHERE user_id = ? AND game = ? AND finished_at IS NOT NULL",
                 (g.user["id"], kind), one=True)["m"]
    return jsonify(score=score, tried=tried, best=best,
                   missed=[{"q": items[i]["q"], "a": items[i]["a"], "ok": items[i]["ok"], "exp": items[i]["exp"]}
                           for i, p in enumerate(picks) if p is not None and p != items[i]["ok"]][:10])


@bp.route("/quiz", endpoint="quiz")
@student_required
def quiz_page():
    pick = request.args.get("topic", "")
    title = f"TOPIC {pick} {quiz.TOPICS[pick][0]}" if pick in quiz.TOPICS else "TOPIC 퀴즈"
    return render_template("student/games/mc.html", game="quiz", title=title, pick=pick, parent="sci",
                           board=("quiz", pick, "/10") if pick in quiz.TOPICS else None,
                           intro="10문제를 풀어요. 처음 보는 문제와 전에 틀린 문제가 먼저 나와요.", topic_label="TOPIC",
                           autostart=request.args.get("go") == "1" and pick in quiz.TOPICS,      # 목록에서 TOPIC을 골라 왔으면 바로 첫 문제
                           topics=[(k, f"TOPIC {k} {v[0]}") for k, v in quiz.TOPICS.items()])


def _quiz_history(topic):
    """이 학생이 이 TOPIC에서 본 진술과 마지막으로 틀렸는지 (최근 40판)."""
    import progress
    hist = {}
    for r in query("""SELECT answer, picks FROM game_rounds WHERE user_id = ? AND game = 'quiz' AND topic = ?
                      AND started_at > ? ORDER BY id DESC LIMIT 40""", (g.user["id"], topic, progress.reset_at(g.user["id"], topic))):
        items, picks = json.loads(r["answer"]), json.loads(r["picks"] or "null") or []
        for i, it in enumerate(items):
            answered = i < len(picks) and picks[i] is not None
            wrong = answered and not _is_right(it, picks[i])
            for st in quiz.statements_of(it):
                if st not in hist:                       # 가장 최근 기록만 쓴다
                    hist[st] = {"wrong": wrong}
    return hist


@bp.route("/quiz/start", methods=["POST"])
@student_required
def quiz_start():
    topic = str(_json_body().get("topic", ""))
    if topic not in quiz.TOPICS:
        abort(400)
    items = quiz.bank_quiz(topic, history=_quiz_history(topic))
    rid = _new_round("quiz", _public(items), items, topic=topic)
    return jsonify(round_id=rid, questions=_public(items))


@bp.route("/quiz/<int:rid>/check", methods=["POST"])
@student_required
def quiz_check(rid):
    return _check_mc(_open_round(rid, "quiz"))


@bp.route("/quiz/<int:rid>/submit", methods=["POST"])
@student_required
def quiz_submit(rid):
    r = _open_round(rid, "quiz")
    label = quiz.TOPICS.get(r["topic"], ("퀴즈",))[0]
    return _grade_mc(r, f"퀴즈({label})")


# ---------- 영단어 (하루 20개 · 복습) ----------

@bp.route("/vocab")
@student_required
def vocab_page():
    day, words = vocab.today_set(g.user["id"])
    return render_template("student/games/vocab.html", day=day, words=[(w, vocab.MEANING[w]) for w in words],
                           v=vocab.stats(g.user["id"]), game="vocab", parent="vocab", resume=_vocab_progress(day),
                           board=("vocab", day["day"], "/20"))


def _vocab_open_round(day):
    """오늘 풀다 만 전 범위 퀴즈 판."""
    return query("""SELECT * FROM game_rounds WHERE user_id = ? AND game = 'vocab' AND topic = ? AND finished_at IS NULL
                    AND date(started_at) = date('now', 'localtime') ORDER BY id DESC LIMIT 1""", (g.user["id"], day["day"]), one=True)


def _vocab_progress(day):
    r = _vocab_open_round(day)
    if r is None:
        return None
    items, picks = json.loads(r["answer"]), json.loads(r["picks"] or "null") or []
    done = 0
    while done < len(picks) and picks[done] is not None:
        done += 1
    if done == 0:
        return None
    score = sum(1 for k in range(done) if _is_right(items[k], picks[k]))
    return {"round": r, "done": done, "total": len(items), "score": score}


@bp.route("/vocab/start", methods=["POST"])
@student_required
def vocab_start():
    day, words = vocab.today_set(g.user["id"])
    if _json_body().get("resume"):
        p = _vocab_progress(day)
        if p:
            return jsonify(round_id=p["round"]["id"], questions=json.loads(p["round"]["payload"]), done=p["done"], score=p["score"])
    items = vocab.quiz_items(words)
    rid = _new_round("vocab", _public(items), items, topic=day["day"])
    return jsonify(round_id=rid, questions=_public(items), done=0, score=0)


@bp.route("/vocab/<int:rid>/check", methods=["POST"])
@student_required
def vocab_check(rid):
    return _check_mc(_open_round(rid, "vocab"))


@bp.route("/vocab/<int:rid>/submit", methods=["POST"])
@student_required
def vocab_submit(rid):
    r = _open_round(rid, "vocab")
    return _grade_mc(r, "영단어", after=lambda items, res: vocab.record(g.user["id"], items, res, day=r["topic"]))


@bp.route("/vocab/review")
@student_required
def vocab_review():
    n = len(vocab.review_words(g.user["id"], limit=999))
    return render_template("student/games/mc.html", game="vocab_review", title="영단어 복습", topics=None, empty=n == 0, parent="vocab",
                           intro=f"틀린 단어 {n}개 중 최근 {min(n, vocab.DAILY)}개를 다시 풀어요. 맞히면 목록에서 빠져요."
                           if n else "복습할 단어가 없어요.")


@bp.route("/vocab/review/start", methods=["POST"])
@student_required
def vocab_review_start():
    words = vocab.review_words(g.user["id"])
    if not words:
        abort(400)
    items = vocab.quiz_items(words)
    rid = _new_round("vocab_review", _public(items), items)
    return jsonify(round_id=rid, questions=_public(items))


@bp.route("/vocab/review/<int:rid>/check", methods=["POST"])
@student_required
def vocab_review_check(rid):
    return _check_mc(_open_round(rid, "vocab_review"))


@bp.route("/vocab/review/<int:rid>/submit", methods=["POST"])
@student_required
def vocab_review_submit(rid):
    r = _open_round(rid, "vocab_review")
    return _grade_mc(r, "영단어 복습", after=lambda items, res: vocab.record(g.user["id"], items, res))


# ---------- 영단어 짝 맞추기: 오늘의 단어를 5쌍씩 ----------

@bp.route("/vocab/match")
@student_required
def vocab_match():
    return render_template("student/games/match.html", best=_best().get("vocab_match:"))


@bp.route("/vocab/match/start", methods=["POST"])
@student_required
def vocab_match_start():
    words = vocab.wide_pool(g.user["id"], 20)          # 오늘 단어 일부 + 복습·본 단어 + 앞으로 나올 단어
    sets = vocab.match_sets(words)
    rid = _new_round("vocab_match", [], [w for st in sets for w in st if not w.get("d")])
    return jsonify(round_id=rid, sets=sets)


@bp.route("/vocab/match/<int:rid>/submit", methods=["POST"])
@student_required
def vocab_match_submit(rid):
    r = _open_round(rid, "vocab_match")
    words = [x["w"] for x in json.loads(r["answer"])]
    body = _json_body()
    wrong = {w for w in body.get("wrong", []) if isinstance(w, str)} & set(words)
    for w in words:
        vocab.mark(g.user["id"], w, w not in wrong)
    secs = body.get("seconds")
    secs = round(float(secs), 1) if isinstance(secs, (int, float)) and 0 < secs < 3600 else None
    _finish(rid, len(words) - len(wrong), len(words))
    return jsonify(score=len(words) - len(wrong), total=len(words), seconds=secs, wrong=sorted(wrong))


# ---------- TOPIC 개념 게임: 중화 반응 · 산화 환원 · 전자 배치 (sci_games) ----------

@bp.route("/play/<game>")
@student_required
def play(game):
    info = sci_games.GAMES.get(game) or abort(404)
    return render_template("student/games/play.html", game=game, info=info, parent="sci",
                           topic_title=quiz.TOPICS[info["topic"]][0], stages=sci_games.STAGES,
                           best=_best().get("play_" + game + ":"))


@bp.route("/play/<game>/start", methods=["POST"])
@student_required
def play_start(game):
    if game not in sci_games.GAMES:
        abort(404)
    pub, ans = sci_games.make_round(game)
    rid = _new_round("play_" + game, pub, ans)
    return jsonify(round_id=rid, stages=pub)


@bp.route("/play/<game>/<int:rid>/check", methods=["POST"])
@student_required
def play_check(game, rid):
    if game not in sci_games.GAMES:
        abort(404)
    r = _open_round(rid, "play_" + game)
    pub, ans = json.loads(r["payload"]), json.loads(r["answer"])
    body = _json_body()
    i = body.get("i")
    if not isinstance(i, int) or not 0 <= i < len(pub):
        abort(400)
    picks = json.loads(r["picks"] or "null") or [None] * len(pub)
    if picks[i] is None:                                   # 한 판에 한 번만 채점
        got = sci_games.check(game, pub[i], ans[i], body.get("pick"))
        if got is None:
            abort(400)
        picks[i] = {"ok": got[0], "res": got[1]}
        execute("UPDATE game_rounds SET picks = ? WHERE id = ?", (json.dumps(picks, ensure_ascii=False), rid))
        _touch(rid)
    score = sum(1 for p in picks if p and p["ok"])
    return jsonify(correct=picks[i]["ok"], score=score, total=len(pub), **picks[i]["res"])


@bp.route("/play/<game>/<int:rid>/submit", methods=["POST"])
@student_required
def play_submit(game, rid):
    if game not in sci_games.GAMES:
        abort(404)
    r = _open_round(rid, "play_" + game)
    picks = json.loads(r["picks"] or "null") or []
    total = len(json.loads(r["answer"]))
    score = sum(1 for p in picks if p and p["ok"])
    _finish(rid, score, total)
    best = query("SELECT MAX(score) AS m FROM game_rounds WHERE user_id = ? AND game = ? AND finished_at IS NOT NULL",
                 (g.user["id"], "play_" + game), one=True)["m"]
    return jsonify(score=score, total=total, best=best)
