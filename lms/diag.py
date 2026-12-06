"""시험지 유형 진단: 새로 가입한 학생이 처음 로그인하면 한 번 답한다 (2026-12-02 운영자 요청).

문항과 판정 규칙은 운영자가 준 설문 그대로다. 화면은 templates/study/diag.html, 저장은 study_diag 표,
막는 곳은 security.login_required (users.need_diag 가 1 인 학생은 이 화면 말고는 열 수 없다).
"""
import json

from db import execute, query

# (열쇠, 이름, 설명)
TYPES = [
    ("time", "시간 부족형", "1~3페이지에서 시간을 다 써서 4페이지를 거의 못 건드려요."),
    ("hard", "고난도 시간 부족형", "4페이지까지 가지만 고난도 문항에서 정답을 내지 못해요."),
    ("concept", "기본 개념 부족형", "1~2페이지의 기본 개념 문항을 자주 틀려요."),
    ("data", "자료 해석 부족형", "그래프, 표, 그림을 해석하는 방법이 아직 익숙하지 않아요."),
    ("stem", "발문/조건 독해 미흡형", "발문과 단서 조건을 건너뛰고 그림과 선지만 보고 풀어요."),
    ("calc", "계산 실수형", "풀이 방법은 맞는데 계산 과정에서 실수해요."),
    ("misread", "선지 오독형", "선지의 크다/작다, 숫자 같은 표현을 잘못 읽어요."),
    ("novel", "낯선 소재 당황형", "기출과 생김새가 다르거나 생소한 소재가 나오면 당황해요."),
    ("inquiry", "탐구문항 부족형", "탐구(실험) 문항이 무엇을 확인하려는지 해석하기 어려워해요."),
    ("axis", "그래프 단위/축 확인 미흡형", "그래프의 축, 단위, 눈금을 확인하지 않고 모양만 봐요."),
    ("contra", "귀류 부족형", "경우를 나눠 모순을 찾는 고난도 문항을 풀지 못해요."),
    ("apply", "개념 적용 부족형", "개념은 알지만 문제 상황에 대입해 응용하지 못해요."),
]
NAME = {k: n for k, n, _ in TYPES}

# 평소 습관 24문항: (유형, 글). 유형마다 두 문항
HABITS = [
    ("time", "4페이지 문제를 읽어보지도 못하고 시험이 끝난다."),
    ("data", "그래프나 표가 무엇을 나타내는지 파악하는 데 오래 걸린다."),
    ("misread", "'크다/작다', '증가/감소'를 반대로 읽어서 틀린다."),
    ("apply", "개념 문제는 맞히는데, 상황이 주어지면 어떤 개념을 써야 할지 모르겠다."),
    ("stem", "문제를 풀 때 발문보다 그림과 선지를 먼저 본다."),
    ("novel", "처음 보는 형태의 그림이 나오면 일단 넘기거나 손을 못 댄다."),
    ("calc", "풀이 방법은 맞았는데 계산이 틀려서 오답이 난다."),
    ("contra", "경우를 나눠 따져야 하는 문제는 어떻게 시작할지 모르겠다."),
    ("concept", "1~2페이지의 쉬운 문제도 개념이 헷갈려서 틀린다."),
    ("axis", "그래프를 보면 축 이름보다 모양부터 본다."),
    ("inquiry", "실험 문제는 무엇을 알아보려는 실험인지 파악하기 어렵다."),
    ("hard", "4페이지까지는 가지만 끝까지 답을 못 내고 찍는다."),
    ("stem", "막혀서 문제를 다시 읽어보면 놓친 조건이 있다."),
    ("time", "1~3페이지에서 한 문제를 오래 붙잡다가 시간이 모자란다."),
    ("axis", "축 방향이나 눈금(예: H-R도 온도 축, 로그 눈금)을 잘못 봐서 틀린다."),
    ("data", "개념은 아는데 자료에서 어디를 봐야 할지 모르겠다."),
    ("calc", "계산을 시험지에 쓰지 않고 머릿속으로 한다."),
    ("misread", "채점하면 '아는 건데 잘못 읽었다' 싶은 문제가 있다."),
    ("hard", "시간이 충분해도 4페이지 문제는 풀 자신이 없다."),
    ("novel", "기출은 잘 풀리는데 사설 모의고사는 점수가 크게 떨어진다."),
    ("inquiry", "실험 과정을 읽는 것만으로 시간이 많이 걸린다."),
    ("concept", "해설을 보면 '이런 개념이 있었나?' 싶다."),
    ("apply", "해설을 보면 '아, 이 개념이었구나' 하고 바로 이해된다."),
    ("contra", "해설에서 '~라고 가정하면 모순'이라는 풀이를 보면 '이걸 어떻게 떠올리지?' 싶다."),
]

# 시험 상황 3문항: (열쇠, 질문, [(값, 글)])
SITUATION = [
    ("q1", "시험이 끝날 때 보통 어디를 풀고 있나요?", [("p3", "3페이지 이전"), ("p4a", "4페이지 앞부분"), ("p4b", "4페이지 뒷부분"), ("done", "다 풀고 검토 중")]),
    ("q2", "1~3페이지를 다 풀었을 때 남은 시간은?", [("nf", "1~3페이지를 다 못 푼다"), ("lt5", "5분 미만"), ("m510", "5~10분"), ("gt10", "10분 이상")]),
    ("q3", "4페이지에서 끝까지 풀어서 답을 낸 문제는 몇 개인가요?", [("0", "0개"), ("12", "1~2개"), ("3", "3개 이상")]),
]

# 해설을 볼 때 (여러 개, 선택)
REACTIONS = [
    ("time", "시간만 있었으면 풀었을 텐데"), ("concept", "해설을 봐도 이해가 잘 안 된다"), ("misread", "'크다'를 '작다'로 봤네"),
    ("data", "그래프에서 이걸 읽는 거였구나"), ("contra", "이렇게 가정해서 푸는 거라고?"), ("stem", "이런 조건이 있었어?"),
    ("novel", "막상 보니 아는 내용인데 처음엔 겁먹었다"), ("calc", "계산만 맞았으면…"), ("apply", "개념은 아는데 여기에 쓰는 거였구나"),
    ("axis", "축이나 단위를 잘못 봤네"), ("hard", "방향은 알겠는데 시간 안에 끝까지는 못 가겠다"), ("inquiry", "실험이 뭘 하려던 건지 이제 알겠다"),
]
SCALE = [(1, "아니다"), (2, "가끔"), (3, "자주"), (4, "항상")]
N_WRONG = 20                # 틀린 문항 번호판 (선택)
TOTAL = len(SITUATION) + len(HABITS)


def read_form(form):
    """폼 → (답, 안 채운 칸 이름들). 답: {q1, q2, q3, wrong: [번호], lik: [1~4 또는 0], p3: [유형]}"""
    ans = {k: form.get(k, "") if form.get(k, "") in [v for v, _ in opts] else "" for k, _, opts in SITUATION}
    ans["wrong"] = sorted({int(x) for x in form.getlist("wrong") if x.isdigit() and 1 <= int(x) <= N_WRONG})
    ans["lik"] = [int(form.get(f"l{i}", "0")) if form.get(f"l{i}", "") in ("1", "2", "3", "4") else 0 for i in range(len(HABITS))]
    ans["p3"] = [k for k, _ in REACTIONS if k in form.getlist("p3")]
    miss = [k for k, _, _ in SITUATION if not ans[k]] + [f"l{i}" for i, v in enumerate(ans["lik"]) if not v]
    return ans, miss


def compute(a):
    """판정. 유형마다 {id, name, desc, avg, score(0~100), flag(해당 여부), ev(근거 글들)}. 규칙은 설문 원본과 같다:
    습관 두 문항 평균이 3.0 이상이면 해당, 2.5 이상이면서 해설 반응에서 같은 유형을 골라도 해당, 시험 상황이 맞아도 해당.
    점수 = 습관 평균 환산(0~100) + 해설 반응 15 + 시험 상황 20, 최대 100."""
    time_obj = a["q1"] == "p3" or a["q2"] in ("lt5", "nf")
    reach = a["q1"] in ("p4a", "p4b", "done")
    hard_obj = reach and not time_obj and a["q3"] in ("0", "12")
    front = sum(1 for n in a["wrong"] if n <= 10)
    obj = {"time": "1~3페이지에서 시간이 모자람" if time_obj else "",
           "hard": ("4페이지에서 답을 낸 문제 " + ("0개" if a["q3"] == "0" else "1~2개")) if hard_obj else "",
           "concept": f"1~10번 오답 {front}개" if front >= 2 else ""}
    out = []
    for tid, name, desc in TYPES:
        v = [a["lik"][i] for i, (k, _) in enumerate(HABITS) if k == tid and a["lik"][i]]
        avg = sum(v) / len(v) if v else 1
        p, o = tid in a["p3"], obj.get(tid, "")
        ev = ([f"평소 습관 평균 {avg:.1f} / 4점"] if avg >= 2.5 else []) + (["해설을 볼 때 고름"] if p else []) + ([o] if o else [])
        out.append({"id": tid, "name": name, "desc": desc, "avg": round(avg, 2),
                    "score": min(100, round((avg - 1) / 3 * 100 + (15 if p else 0) + (20 if o else 0))),
                    "flag": avg >= 3 or (avg >= 2.5 and p) or bool(o), "ev": ev})
    return out


def save(user_id, ans):
    res = compute(ans)
    execute("""INSERT INTO study_diag (user_id, answers, result) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET answers = excluded.answers, result = excluded.result, done_at = datetime('now', 'localtime')""",
            (user_id, json.dumps(ans, ensure_ascii=False), json.dumps(res, ensure_ascii=False)))
    execute("UPDATE users SET need_diag = 0 WHERE id = ?", (user_id,))
    return res


def save_onsite(user_id):
    """현장 강의에서 종이로 냈다고 한 학생: 답 없이 표시만 남기고 문을 연다."""
    execute("""INSERT INTO study_diag (user_id, answers, result) VALUES (?, '{"onsite": true}', '[]')
               ON CONFLICT(user_id) DO NOTHING""", (user_id,))
    execute("UPDATE users SET need_diag = 0 WHERE id = ?", (user_id,))


def load(user_id):
    """저장된 진단: {res: [...], flagged: [해당 유형, 점수 높은 순], ranked: [전체, 점수 높은 순], done_at} 또는 None"""
    r = query("SELECT result, done_at FROM study_diag WHERE user_id = ?", (user_id,), one=True)
    if r is None:
        return None
    res = json.loads(r["result"])
    ranked = sorted(res, key=lambda x: -x["score"])
    return {"res": res, "flagged": [x for x in ranked if x["flag"]], "ranked": ranked, "done_at": r["done_at"], "onsite": not res}
