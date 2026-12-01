# 앱 심사용 데이터: 전용 반 'App Review'(학생 12명), 전용 교재 'Review Test', 'Review Mock' 각 3회, 공지 2건, 수업 기록 2건.
# 기존 데이터는 건드리지 않고 추가만 한다. 두 번 돌리면 아무것도 하지 않는다. 연락처는 넣지 않는다(문자가 나갈 수 없게).
# 실행: 컨테이너 안에서 python seed_review.py  (가입에 쓸 학생코드 한 개를 마지막 줄에 찍는다)
import io
import random
import sys

from openpyxl import Workbook

from app import create_app

CLS = "App Review"
UNITS = ["물질의 규칙성", "화학 결합", "지권의 변화", "역학 시스템", "생명 시스템"]
DATES = ["2026-11-16", "2026-11-23", "2026-11-30"]


def workbook(names, n, pts, rng, lift):
    """OMR 시트(정답, 배점 줄 포함)와 문항정보 시트. lift: 회차가 지날수록 조금씩 오르는 정도"""
    key = [rng.randint(1, 5) for _ in range(n)]
    key[6] = 5                                          # 7번은 합답형 예시
    wb = Workbook(); ws = wb.active; ws.title = "OMR"
    ws.append(["이름", "수험번호", "반"] + list(range(1, n + 1)))
    ws.append(["정답", "", ""] + key)
    ws.append(["배점", "", ""] + pts)
    for i, (name, no) in enumerate(names):
        skill = 0.5 + 0.035 * ((i * 5 + 6) % 12) + lift     # 학생마다 다른 실력 (0.5 ~ 0.9)
        row = []
        for q, k in enumerate(key):
            hard = 0.22 if q >= n * 2 // 3 else 0
            if rng.random() < skill - hard:
                row.append(k)
            elif q == 6:
                row.append(rng.choice([3, 3, 4, 1]))
            else:
                row.append(rng.choice([c for c in range(1, 6) if c != k]))
        ws.append([name, no, CLS] + row)
    info = wb.create_sheet("문항정보")
    info.append(["문항번호", "정답", "배점", "단원", "핵심개념", "문항형식", "선지구성", "보기함정", "선지분석"])
    for q in range(1, n + 1):
        k = key[q - 1]
        if q == 7:
            info.append([q, k, pts[q - 1], "산과 염기", "중화 반응 그래프", "합답형", "①ㄱ ②ㄴ ③ㄱ,ㄷ ④ㄴ,ㄷ ⑤ㄱ,ㄴ,ㄷ",
                         "ㄱ(O): 혼합 용액 속 이온 수를 섞기 전과 같다고 봄 [개념 부족] / ㄴ(O): 그래프 x축을 넣은 부피가 아니라 시간으로 읽음 [자료 해석] / ㄷ(O): 단위 환산을 빠뜨림 [계산 실수]", ""])
        else:
            o = [c for c in range(1, 6) if c != k]
            info.append([q, k, pts[q - 1], UNITS[q % len(UNITS)], "", "일반", "", "",
                         f"{o[0]}번: 개념의 정의를 반대로 기억함(개념 부족) / {o[1]}번: 문제의 조건 하나를 놓침(조건 독해) / "
                         f"{o[2]}번: 자료의 축을 바꿔 읽음(자료 해석) / {o[3]}번: 계산 과정에서 단위를 빠뜨림(계산 실수)"])
    buf = io.BytesIO(); wb.save(buf)
    return buf.getvalue()


app = create_app()
with app.app_context():
    from db import execute, join_code_taken, new_join_code, new_student_code, query
    import exams
    if query("SELECT 1 FROM classes WHERE name = ?", (CLS,), one=True):
        print("이미 있어요. 아무것도 하지 않았어요.")
        sys.exit(0)
    cid = execute("INSERT INTO classes (name, description, track, join_open, join_code) VALUES (?, '', '재종', 0, ?)",
                  (CLS, new_join_code(join_code_taken)))
    names = [(f"Review {chr(65 + i)}", f"review-{i + 1:02d}") for i in range(12)]
    for name, no in names:
        execute("INSERT INTO students (class_id, name, student_no) VALUES (?, ?, ?)", (cid, name, no))
    for title, kind, n, pts in (("Review Test", "복습 테스트", 10, [1] * 10), ("Review Mock", "모의고사", 25, [2] * 25)):
        bid = execute("INSERT INTO books (title, subject, expires_on, kind) VALUES (?, '통합과학', '2099-12-31', ?)", (title, kind))
        for rno in (1, 2, 3):
            mid = execute("INSERT INTO mocks (book_id, round_no, n_items, full_score, answer_key, points) VALUES (?, ?, 0, 0, '[]', '[]')", (bid, rno))
            with app.test_request_context():
                r = exams.apply_upload(mid, workbook(names, n, pts, random.Random(f"{title}{rno}"), 0.03 * (rno - 1)), "review.xlsx", None)
            execute("UPDATE mocks SET exam_date = ? WHERE id = ?", (DATES[rno - 1], mid))
            print(title, f"{rno}회", r["summary"])
    for tag, title, body in (("공지", "12월 1주 수업 안내", "12월 1주 수업은 평소와 같은 시간에 진행합니다. 교재와 필기구를 준비해 주세요."),
                             ("일정", "모의고사 4회 일정", "모의고사 4회는 12월 7일 수업 시작 직후에 봅니다. 범위는 1단원부터 3단원입니다.")):
        execute("INSERT INTO notices (class_id, tag, title, body) VALUES (?, ?, ?, ?)", (cid, tag, title, body))
    for day, title, body in (("2026-11-23", "화학 결합 정리", "이온 결합과 공유 결합의 차이, 전자 배치로 결합을 예측하는 방법을 정리했습니다."),
                             ("2026-11-30", "지권의 변화", "판 경계의 세 종류와 각 경계에서 일어나는 지각 변동을 다뤘습니다.")):
        execute("INSERT INTO lessons (class_id, day, title, body) VALUES (?, ?, ?, ?)", (cid, day, title, body))
    code = new_student_code()
    execute("INSERT INTO student_codes (class_id, code, memo) VALUES (?, ?, 'App Review')", (cid, code))
    print("CODE", code)
