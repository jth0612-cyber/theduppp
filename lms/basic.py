"""통합과학 기본 설문: 새로 가입한 학생이 맨 처음 한 번 답한다 (시험지 유형 진단 diag.py 보다 먼저).

문항은 운영자가 준 종이 설문(기본_설문.pdf) 그대로이고, 화면은 templates/study/basic.html, 저장은 study_basic 표.
현장 강의에서 종이로 이미 낸 학생은 답하지 않고 넘어간다 (onsite = 1).
users.need_diag: 2 = 기본 설문부터, 1 = 진단만 남음, 0 = 끝.
"""
import json

from db import execute, query

GRADE = [("g3", "고3"), ("n", "N수")]
SUBJ = [("phy", "물리학"), ("chem", "화학"), ("bio", "생명과학"), ("earth", "지구과학"), ("none", "안 들음")]
HIST = [("h1", "고1 내신 때만"), ("h2", "고1 내신 + 고2 이후에도"), ("h3", "고1 이후로 안 함"), ("h4", "제대로 해본 적 없음")]
EXP = [("lec", "인강"), ("acad", "학원, 과외"), ("none", "없음")]
GOAL = [("1", "1등급"), ("2", "2등급"), ("3", "3등급"), ("4", "4등급 이하")]
AREA = [("phy", "물리"), ("chem", "화학"), ("bio", "생명"), ("earth", "지구"), ("mix", "융합 문항")]
LEVEL = [("base", "기본 개념"), ("semi", "준킬러"), ("killer", "킬러")]

ONE = {"grade": GRADE, "hist": HIST, "hard1": AREA, "up": AREA, "level": LEVEL}      # 하나만 고르는 필수 문항
ONE_OPT = {"goal": GOAL, "hard2": AREA}                                              # 하나만 고르는 선택 문항
MANY = {"subj": SUBJ, "exp": EXP}                                                    # 모두 고르는 필수 문항
TEXT = {"school": 40, "prev": 40, "with": 80, "score": 6, "rank": 2, "want": 500, "note": 500, "ask": 500}
TOTAL = len(ONE) + len(MANY)


def read_form(form):
    """폼 → (답, 빠진 필수 문항 이름들)."""
    a, miss = {}, []
    for k, opts in ONE.items():
        v = form.get(k, "")
        a[k] = v if v in dict(opts) else ""
        if not a[k]:
            miss.append(k)
    for k, opts in ONE_OPT.items():
        v = form.get(k, "")
        a[k] = v if v in dict(opts) else ""
    for k, opts in MANY.items():
        vs = [v for v in form.getlist(k) if v in dict(opts)]
        if len(vs) > 1:                                    # '안 들음', '없음'은 다른 것과 함께 고르면 뺀다
            vs = [v for v in vs if v != "none"]
        a[k] = vs
        if not vs:
            miss.append(k)
    for k, n in TEXT.items():
        a[k] = (form.get(k) or "").strip()[:n]
    if a["hard2"] == a["hard1"]:
        a["hard2"] = ""
    return a, miss


def save(user_id, ans=None, onsite=False):
    """답(또는 현장 제출 표시)을 남기고 다음 단계(시험지 유형 진단)로 넘긴다."""
    execute("""INSERT INTO study_basic (user_id, answers, onsite) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET answers = excluded.answers, onsite = excluded.onsite, done_at = datetime('now', 'localtime')""",
            (user_id, json.dumps(ans or {}, ensure_ascii=False), 1 if onsite else 0))
    execute("UPDATE users SET need_diag = 1 WHERE id = ? AND need_diag = 2", (user_id,))


def load(user_id):
    """강사 화면용: {onsite, done_at, rows: [(이름표, 값)]}. 답한 적이 없으면 None."""
    r = query("SELECT answers, onsite, done_at FROM study_basic WHERE user_id = ?", (user_id,), one=True)
    if not r:
        return None
    a = json.loads(r["answers"] or "{}")
    name = lambda opts, v: dict(opts).get(v, "")                                     # noqa: E731
    many = lambda opts, vs: ", ".join(dict(opts)[v] for v in vs or [] if v in dict(opts))   # noqa: E731
    hard = " / ".join(x for x in (name(AREA, a.get("hard1")), name(AREA, a.get("hard2"))) if x)
    score = " / ".join(x for x in ((a.get("score") and a["score"] + "점"), (a.get("rank") and a["rank"] + "등급")) if x)
    rows = [("학교", a.get("school")), ("학년", name(GRADE, a.get("grade"))), ("고2 때 들은 과학 과목", many(SUBJ, a.get("subj"))),
            ("작년 수능 탐구 과목", a.get("prev")), ("통합과학 공부 이력", name(HIST, a.get("hist"))),
            ("인강, 학원 경험", many(EXP, a.get("exp"))), ("같이 듣는 수업, 교재", a.get("with")),
            ("최근 성적", score), ("목표 등급", name(GOAL, a.get("goal"))), ("어려워하는 영역 (1, 2순위)", hard),
            ("가장 올리고 싶은 영역", name(AREA, a.get("up"))), ("가장 극복하고 싶은 문항 유형", name(LEVEL, a.get("level"))),
            ("이 수업에서 꼭 얻고 싶은 것", a.get("want")), ("선생님이 알아두면 좋은 점", a.get("note")), ("궁금한 점", a.get("ask"))]
    return {"onsite": bool(r["onsite"]), "done_at": r["done_at"], "rows": [(k, v) for k, v in rows if v]}
