"""공부 도구 점검: 오답 노트, 개념 카드, 시간표, 과제, 리포트, FAQ, 설치·알림.
python -m unittest discover tests"""
import io
import json
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402
from db import execute, query  # noqa: E402
from security import hash_password  # noqa: E402
from tests.test_books import STU_PW, TEACHER_PW  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
KEY25 = "1435253411243155214331524"


class StudyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True, "WTF_CSRF_ENABLED": False, "ANALYSIS_TTL": 0,
            "DATABASE": os.path.join(self.tmp.name, "t.sqlite3"),
            "UPLOAD_DIR": os.path.join(self.tmp.name, "up"),
            "VAPID_PATH": os.path.join(self.tmp.name, "vapid.pem"),
        })
        os.makedirs(self.app.config["UPLOAD_DIR"], exist_ok=True)
        with self.app.app_context():
            from db import init_db
            init_db(self.app.config["DATABASE"])
            execute("INSERT INTO users (role, username, password_hash) VALUES ('teacher', 'teacher', ?)",
                    (hash_password(TEACHER_PW),))
            self.cid = execute("INSERT INTO classes (name, join_code) VALUES ('A반', 'AAAAAAAA')")
            self.cid2 = execute("INSERT INTO classes (name, join_code) VALUES ('B반', 'BBBBBBBB')")
            for i, cid in enumerate([self.cid, self.cid, self.cid2]):
                sid = execute("INSERT INTO students (class_id, name, student_no) VALUES (?, ?, ?)",
                              (cid, f"학생{i}", f"S{i:03d}"))
                execute("""INSERT INTO users (role, username, nickname, password_hash, student_id)
                           VALUES ('student', ?, ?, ?, ?)""", (f"S{i:03d}", f"닉{i}", hash_password(STU_PW), sid))
        from views import auth
        auth._ip_attempts.clear()
        self.t = self.app.test_client()
        self.t.post("/login", data={"username": "teacher", "password": TEACHER_PW})

    def tearDown(self):
        with self.app.app_context():
            from db import close_db
            close_db()
        self.tmp.cleanup()

    def student(self, i):
        c = self.app.test_client()
        self.assertEqual(c.post("/login", data={"username": f"S{i:03d}", "password": STU_PW}).status_code, 302)
        return c

    def q(self, sql, args=(), one=False):
        with self.app.app_context():
            return query(sql, args, one)

    # 1
    def parent_page(self, sid):
        from views import care
        with self.app.app_context():
            tok = care.parent_token(sid)
        r = self.app.test_client().get(f"/p/{tok}")
        self.assertEqual(r.status_code, 200)
        return r.data.decode()

    def test_guide_removed(self):
        s = self.student(0)
        self.assertEqual(s.get("/s/guide").status_code, 404)
        self.assertNotIn("내 공부법", s.get("/s/").data.decode())

    # 2
    def test_wrong_notes(self):
        r = self.t.post("/t/books", data={"title": "실전", "subject": "통합과학", "expires_on": "2099-12-31"})
        bid = int(r.headers["Location"].rsplit("/", 1)[-1])
        self.t.post(f"/t/books/{bid}/mocks", data={"round_no": "1", "n_items": "25", "full_score": "50",
                                                   "answer_key": KEY25, "high_items": "21-25", "low_items": "1-5"})
        mid = self.q("SELECT id FROM mocks WHERE book_id = ?", (bid,), one=True)["id"]
        s = self.student(0)
        ans = ("2" if KEY25[0] != "2" else "3") + KEY25[1:24] + ("2" if KEY25[24] != "2" else "3")
        import io as _io                                                  # 강사가 OMR 결과(CSV)를 올린다
        csv = "학생코드,답안\nS000,%s\nS001,%s\n" % (ans, KEY25)                # S001 은 다 맞았다
        self.t.post(f"/t/mocks/{mid}/omr", data={"file": (_io.BytesIO(csv.encode()), "omr.csv")}, content_type="multipart/form-data")
        # 채점 알림은 학생마다 한 번만: 보낸 기록이 남고, 결과를 다시 올려도 또 보내지 않는다
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM mock_entries WHERE notified = 0", one=True)["n"], 0)
        self.t.post(f"/t/mocks/{mid}/omr", data={"file": (_io.BytesIO(csv.encode()), "omr.csv")}, content_type="multipart/form-data")
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM mock_entries WHERE notified = 0", one=True)["n"], 0)
        page = s.get("/s/wrong").data.decode()
        self.assertNotIn(KEY25, page)
        self.assertNotIn("계산을 실수했어요", page)                    # 목록에는 회차와 점수만
        self.assertIn(f'href="/s/analysis?mock={mid}#wr"', page)      # 회차를 누르면 그 회차 성적표의 오답 분석으로
        r = s.get(f"/s/wrong/{mid}")                                  # 예전 주소도 같은 곳으로 보낸다
        self.assertEqual((r.status_code, r.headers["Location"]), (302, f"/s/analysis?mock={mid}#wr"))
        page = s.get(f"/s/analysis?mock={mid}").data.decode()
        self.assertIn("<b>계산 실수</b>계산을 실수했어요.", page)      # 문장은 그대로, 앞에 짧은 이름
        self.assertLess(page.index("선지의 내용을 잘못 읽었어요"), page.index("계산을 실수했어요"))   # 읽기와 해석 셋 다음에 계산
        self.assertIn('data-wr-item="1"', page); self.assertIn('data-wr-item="25"', page)
        self.assertIn("이유 2문항 남음", page)
        self.assertIn("학부모 리포트에도 보여요", page)
        self.assertEqual(page.count('<button type="button" data-no='), 23)     # 번호판에는 맞힌 문항만
        self.assertNotIn('data-no="1"', page)
        # 이유는 여러 개. 대표 유형은 고른 것 중 목록에서 앞선 것. 맞힌 문항만 '확신 없음', '찍어서 맞힘'에 남는다
        s.post(f"/s/wrong/{mid}", data={"r1": ["calc", "cond", "없는것"], "r2": "calc", "lucky": "1", "unsure": ["1", "3", "4"], "guess": ["5", "25", "99"]})
        n = self.q("SELECT * FROM wrong_notes WHERE item_no = 1", one=True)
        self.assertEqual((n["reason"], n["reasons"]), ("조건 독해", "cond,calc"))
        self.assertIsNone(self.q("SELECT 1 FROM wrong_notes WHERE item_no = 2", one=True))             # 맞힌 문항에는 이유가 안 붙는다
        c = self.q("SELECT * FROM wrong_checks", one=True)
        self.assertEqual((c["unsure"], c["guess"]), ("3,4", "5"))
        for page in (self.t.get("/t/students/1/report").data.decode(), s.get(f"/s/analysis?mock={mid}").data.decode()):
            self.assertIn("확신 없이 맞힘", page); self.assertIn("3, 4번", page); self.assertIn("찍어서 맞힘", page)
        page = self.parent_page(1)
        self.assertNotIn("맞힘", page)
        self.assertIn('<span class="pr-chip">조건 독해</span><span class="pr-chip">계산 실수</span>', page)
        r = s.post(f"/s/wrong/{mid}", data={"auto": "1", "r25": "calc"})                               # 문항을 넘길 때의 자동 저장
        self.assertEqual(r.status_code, 204)
        self.assertEqual(self.q("SELECT reasons FROM wrong_notes WHERE item_no = 25", one=True)["reasons"], "calc")
        s.post(f"/s/wrong/{mid}", data={"auto": "1", "item": "25"})                                    # 고른 것을 모두 풀면 안 고른 문항으로
        self.assertEqual(self.q("SELECT reasons FROM wrong_notes WHERE item_no = 25", one=True)["reasons"], "")
        self.assertEqual(self.q("SELECT reasons FROM wrong_notes WHERE item_no = 1", one=True)["reasons"], "cond,calc")   # 다른 문항은 그대로
        s.post(f"/s/wrong/{mid}", data={"auto": "1", "item": "25", "r25": "calc"})
        s.post(f"/s/wrong/{mid}", data={"lucky": "1", "unsure": ["3"], "guess": ["3", "5"]})          # 한 문항은 한쪽에만
        c = self.q("SELECT * FROM wrong_checks", one=True)
        self.assertEqual((c["unsure"], c["guess"]), ("3", "5"))                 # 학부모 리포트에는 내지 않는다 (운영자 결정 2026-11-29)
        s.post(f"/s/wrong/{mid}", data={"r25": "time", "lucky": "0"})                                  # X: 번호를 비운다
        self.assertNotIn("확신 없이 맞힘", self.t.get("/t/students/1/report").data.decode())
        c = self.q("SELECT * FROM wrong_checks", one=True)
        self.assertEqual((c["unsure"], c["guess"]), ("", ""))
        self.assertEqual(self.q("SELECT reasons FROM wrong_notes WHERE item_no = 1", one=True)["reasons"], "cond,calc")   # 안 보낸 문항은 그대로
        self.assertIn("기록 완료", s.get("/s/wrong").data.decode())
        self.assertNotIn(f'mock={mid}#wr', s.get("/s/wrong?view=open").data.decode())
        self.assertIn("기록 완료", s.get(f"/s/analysis?mock={mid}").data.decode())
        s1 = self.student(1)                                                                           # 다 맞은 학생: 맞힌 문항 물음부터
        self.assertIn("다 맞음", s1.get("/s/wrong").data.decode())
        self.assertIn("맞힌 문항 확인 남음", s1.get("/s/wrong?view=open").data.decode())
        page = s1.get(f"/s/analysis?mock={mid}").data.decode()
        self.assertNotIn("data-wr-item", page)
        self.assertIn("data-wr-board", page)
        s1.post(f"/s/wrong/{mid}", data={"lucky": "1", "guess": "7"})
        self.assertEqual(self.q("SELECT guess FROM wrong_checks ORDER BY rowid DESC", one=True)["guess"], "7")
        self.assertEqual(s1.get(f"/s/wrong/{mid + 99}").status_code, 404)                              # 없는 회차
        self.assertIn("조건 독해", self.t.get("/t/students/1/report").data.decode())      # 리포트에는 대표 유형

    # 3
    def test_timetable_and_dday(self):
        self.t.post("/t/timetable", data={"exam_day": (date.today() + timedelta(days=10)).isoformat(), "exam_label": "수능"})
        wd = date.today().weekday()
        s = self.student(0)
        # 학생이 스스로 넣는다 (여러 요일 한 번에)
        s.post("/s/timetable", data={"weekday": [str(wd), str((wd + 2) % 7)], "starts": "13:00", "ends": "15:50",
                                     "title": "통합과학 정규", "room": "302호"})
        s.post("/s/timetable", data={"weekday": "1", "starts": "15:00", "ends": "14:00", "title": "거꾸로"})   # 끝이 시작보다 빠름
        r = s.post("/s/timetable", data={"weekday": str(wd), "starts": "15:00", "ends": "16:00", "title": "겹침"}, follow_redirects=True)
        self.assertIn("시간이 중복돼요", r.data.decode())
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM my_timetable", one=True)["n"], 2)
        page = s.get("/s/timetable").data.decode()
        self.assertIn("D-10", page)
        self.assertIn("302호", page)
        self.assertIn("13:00–15:50", page)
        self.assertIn("tt-block tone-", page)
        self.assertEqual(s.get("/s/").status_code, 200)
        self.assertNotIn("13:00–15:50", self.student(1).get("/s/timetable").data.decode())   # 같은 반 친구에게도 안 보임 (내 시간표)
        # 고치기·지우기는 본인 것만
        tid = self.q("SELECT id FROM my_timetable ORDER BY id LIMIT 1", one=True)["id"]
        self.assertEqual(self.student(1).post(f"/s/timetable/{tid}", data={"action": "delete"}).status_code, 404)
        s.post(f"/s/timetable/{tid}", data={"weekday": str(wd), "starts": "09:00", "ends": "10:30", "title": "아침 자습", "room": ""})
        self.assertEqual(self.q("SELECT starts, title FROM my_timetable WHERE id = ?", (tid,), one=True)["title"], "아침 자습")
        s.post(f"/s/timetable/{tid}", data={"action": "delete"})
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM my_timetable", one=True)["n"], 1)
        self.assertEqual(s.get("/s/calendar").status_code, 404)

    # 7 과제: 정답·해설 PDF → 학생 답 입력 → 채점·분석
    def test_report_access(self):
        self.assertEqual(self.t.get("/t/students/1/report").status_code, 200)
        s = self.student(0)
        self.assertIn("학생0", s.get("/s/report").data.decode())
        self.assertEqual(s.get("/t/students/2/report").status_code, 403)

    # 8
    def test_faq(self):
        sid = self.q("SELECT id FROM students WHERE student_no = 'S000'", one=True)["id"]
        with self.app.app_context():
            qid = execute("INSERT INTO questions (student_id, title, body, qtype) VALUES (?, '몰 질문', '본문', '학습질문')",
                          (sid,))
        self.assertNotIn("자주 묻는 질문", self.student(1).get("/s/questions").data.decode())
        self.t.post(f"/t/questions/{qid}/faq")
        page = self.student(1).get("/s/questions").data.decode()
        self.assertIn("자주 묻는 질문", page)
        self.assertIn("몰 질문", page)

    # 9, 10
    def test_pwa_and_push(self):
        m = self.t.get("/manifest.webmanifest")
        self.assertEqual(m.mimetype, "application/manifest+json")
        self.assertEqual(json.loads(m.data)["display"], "standalone")
        sw = self.t.get("/sw.js")
        self.assertEqual(sw.headers["Service-Worker-Allowed"], "/")
        s = self.student(0)
        key = s.get("/push/key").get_json()["key"]
        self.assertGreater(len(key), 60)
        sub = {"endpoint": "https://fcm.googleapis.com/fcm/send/abc", "keys": {"p256dh": "x" * 80, "auth": "y" * 20}}
        self.assertEqual(s.post("/push/subscribe", json=sub).status_code, 200)
        for bad in ("https://push.example.com/abc", "https://evilfcm.googleapis.com/abc", "https://fcm.googleapis.com.evil.kr/abc"):
            self.assertEqual(s.post("/push/subscribe", json=dict(sub, endpoint=bad)).status_code, 400)   # E2: 푸시 서버가 아닌 주소
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM push_subs", one=True)["n"], 1)
        self.assertEqual(s.post("/push/subscribe", json={"endpoint": "http://x"}).status_code, 400)
        s.post("/push/unsubscribe", json={"endpoint": sub["endpoint"]})
        self.assertEqual(self.q("SELECT COUNT(*) AS n FROM push_subs", one=True)["n"], 0)
        self.assertEqual(self.app.test_client().post("/push/subscribe", json=sub).status_code, 302)  # 로그인 필요

