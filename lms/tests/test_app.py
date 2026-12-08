"""기능·보안 점검: python -m unittest discover tests"""
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import create_app  # noqa: E402


def right_pick(a):
    """문제 형식별 정답 (서버에 저장된 정답에서)."""
    k = a.get("kind")
    if k in ("spell", "num"):
        return a["answer_text"].split(" ")[0] if k == "num" else a["answer_text"]
    if k in ("sort", "order"):
        return a["answer_list"]
    return a["answer_index"]


def wrong_pick(a):
    k = a.get("kind")
    if k == "spell":
        return "zzzz"
    if k == "num":
        return str(a["answer_num"] + 1)
    if k == "sort":
        return [(b + 1) % len(a["bins"]) for b in a["answer_list"]]
    if k == "order":
        return list(reversed(a["answer_list"]))
    return (a["answer_index"] + 1) % len(a["choices"])
from db import execute, query  # noqa: E402
from security import hash_password  # noqa: E402

TEACHER_PW = "Teach3r!pass"
def _png():
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (1, 1), "white").save(buf, "PNG")
    return buf.getvalue()


PNG = _png()   # 진짜 사진 (올린 사진은 저장할 때 열어 보고 다시 인코딩한다)


class AppTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "DATABASE": os.path.join(self.tmp.name, "t.sqlite3"),
            "UPLOAD_DIR": os.path.join(self.tmp.name, "up"),
        })
        os.makedirs(self.app.config["UPLOAD_DIR"], exist_ok=True)
        with self.app.app_context():
            from db import init_db
            init_db(self.app.config["DATABASE"])
            execute("INSERT INTO users (role, username, password_hash) VALUES ('teacher', 'teacher', ?)",
                    (hash_password(TEACHER_PW),))
        self.c = self.app.test_client()
        from views import auth
        auth._ip_attempts.clear()

    def tearDown(self):
        with self.app.app_context():
            from db import close_db
            close_db()
        self.tmp.cleanup()

    def login(self, client, user, pw):
        return client.post("/login", data={"username": user, "password": pw})

    def setup_class_with_students(self):
        self.login(self.c, "teacher", TEACHER_PW)
        r = self.c.post("/t/classes", data={"name": "A반"})
        cid = int(r.headers["Location"].rsplit("/", 1)[-1])
        csv_data = "이름,수험번호,연락처,목표,메모\n김민수,A001,010-1111-2222,서울대,=CMD()\n이영희,A002,,,\n"
        self.c.post(f"/t/classes/{cid}/import",
                    data={"csv": (io.BytesIO(csv_data.encode("cp949")), "s.csv")},
                    content_type="multipart/form-data")
        return cid

    def issue_accounts(self, cid):
        r = self.c.post(f"/t/classes/{cid}/accounts")
        text = r.data.decode("utf-8-sig")
        return {m[0]: m[1] for m in re.findall(r"(A\d+),(\w+)", text)}

    def student_client(self, username, temp):
        sc = self.app.test_client()
        self.login(sc, username, temp)
        new_pw = "Student!2026"
        sc.post("/password", data={"current": temp, "new": new_pw, "confirm": new_pw})
        return sc

    def ask(self, client, title, body="본문", qtype="학습질문", image=True):
        data = {"title": title, "body": body, "qtype": qtype}
        if image:
            data["image"] = (io.BytesIO(PNG), "q.png")
        r = client.post("/s/inquiry" if qtype == "행정문의" else "/s/questions", data=data, content_type="multipart/form-data")
        return int(r.headers["Location"].split("?")[0].rsplit("/", 1)[-1])

    # ---------- 기능 ----------

    def test_full_flow(self):
        cid = self.setup_class_with_students()
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM students", one=True)["n"], 2)
            row = query("SELECT phone_enc FROM students WHERE student_no='A001'", one=True)
            self.assertNotIn("010", row["phone_enc"])  # 연락처는 암호화 저장

        with self.app.app_context():
            ids = {s["student_no"]: s["id"] for s in query("SELECT id, student_no FROM students")}
        self.assertEqual(self.c.post(f"/t/classes/{cid}/exams", data={"name": "주간1"}).status_code, 404)   # 수기 점수 입력 없음
        page = self.c.get(f"/t/students/{ids['A001']}").data.decode()
        self.assertIn("010-1111-2222", page)

        accounts = self.issue_accounts(cid)
        self.assertEqual(set(accounts), {"A001", "A002"})

        sc = self.student_client("A001", accounts["A001"])
        self.assertEqual(sc.get("/s/").status_code, 200)
        qid = self.ask(sc, "22번", "모르겠어요")
        self.c.post(f"/t/questions/{qid}", data={"body": "이렇게 풀어요"})
        self.assertIn("이렇게 풀어요", sc.get(f"/s/questions/{qid}").data.decode())
        self.assertEqual(sc.get("/s/scores").status_code, 200)

    # ---------- 보안 ----------

    def test_student_cannot_access_teacher_or_other_students(self):
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        s1 = self.student_client("A001", accounts["A001"])
        s2 = self.student_client("A002", accounts["A002"])

        self.assertEqual(s1.get("/t/").status_code, 403)
        self.assertEqual(s1.get("/t/students").status_code, 403)
        self.assertEqual(s1.post(f"/t/classes/{cid}/accounts").status_code, 403)

        qid = self.ask(s1, "비밀", "x")
        with self.app.app_context():
            fid = query("SELECT image_id FROM questions WHERE id=?", (qid,), one=True)["image_id"]
        # Q&A 게시판은 공개: 다른 학생도 질문과 사진을 볼 수 있다
        self.assertEqual(s2.get(f"/s/file/{fid}").status_code, 200)
        self.assertEqual(s1.get(f"/s/file/{fid}").status_code, 200)
        # 하지만 남의 질문은 삭제할 수 없다
        self.assertEqual(s2.post(f"/s/questions/{qid}/delete").status_code, 404)
        # 남의 성적·학생 정보 페이지는 여전히 차단
        self.assertEqual(s2.get("/t/students").status_code, 403)

    def test_public_board_shows_nickname_not_real_name(self):
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        s1 = self.student_client("A001", accounts["A001"])
        s2 = self.student_client("A002", accounts["A002"])
        qid = self.ask(s1, "공개질문")
        with self.app.app_context():
            nick = query("SELECT nickname FROM users WHERE username = 'A001'", one=True)["nickname"]
        for page in (s2.get("/s/questions").data.decode(), s2.get(f"/s/questions/{qid}").data.decode()):
            self.assertIn("공개질문", page)
            self.assertIn(nick, page)
            self.assertNotIn("김민수", page)   # 실명 노출 금지
            self.assertNotIn("A001", page)     # 수험번호 노출 금지
        mine = s2.get("/s/questions?view=mine").data.decode()
        self.assertNotIn("공개질문", mine)

    def test_nickname_auto_assigned(self):
        from nickname import ANIMALS, MODIFIERS, generate_nickname
        self.assertNotIn("코알라", ANIMALS)
        self.assertNotIn("부엉이", ANIMALS)
        self.assertFalse([m for m in MODIFIERS if m.startswith("노")])
        cid = self.setup_class_with_students()
        self.issue_accounts(cid)
        with self.app.app_context():
            nicks = [r["nickname"] for r in query("SELECT nickname FROM users WHERE role = 'student'")]
        self.assertEqual(len(nicks), 2)
        self.assertEqual(len(set(nicks)), 2)
        for n in nicks:
            mod, animal = n.split(" ")
            self.assertIn(mod, MODIFIERS)
            self.assertIn(animal, ANIMALS)
        # 예전에 배정된, 이제 쓰지 않는 닉네임은 서버가 켜질 때 다시 뽑힌다
        from nickname import is_banned
        with self.app.app_context():
            execute("UPDATE users SET nickname = '노래하는 코알라' WHERE id = (SELECT MIN(id) FROM users WHERE role = 'student')")
            import db as _db
            _db.init_db(self.app.config["DATABASE"])
            self.assertFalse([r["nickname"] for r in query("SELECT nickname FROM users WHERE role = 'student'") if is_banned(r["nickname"])])
        # 1000명 넘게 만들어도 중복 없음
        taken = set()
        for _ in range(3000):
            taken.add(generate_nickname(lambda x: x in taken))
        self.assertEqual(len(taken), 3000)
        self.assertFalse(any("코알라" in n for n in taken))

    def test_material_only_for_own_class(self):
        cid = self.setup_class_with_students()
        r = self.c.post("/t/classes", data={"name": "다른반"})
        other = int(r.headers["Location"].rsplit("/", 1)[-1])
        self.c.post(f"/t/classes/{other}/materials", data={"title": "x", "file": (io.BytesIO(b"%PDF-1.4 test"), "a.pdf")},
                    content_type="multipart/form-data")
        with self.app.app_context():
            fid = query("SELECT file_id FROM materials", one=True)["file_id"]
        accounts = self.issue_accounts(cid)
        s1 = self.student_client("A001", accounts["A001"])
        self.assertEqual(s1.get(f"/s/file/{fid}").status_code, 404)

    def test_upload_validation(self):
        cid = self.setup_class_with_students()
        for name, data in [("evil.html", b"<script>"), ("fake.pdf", b"<html>not pdf"), ("x.exe", b"MZ")]:
            self.c.post(f"/t/classes/{cid}/materials", data={"title": "x", "file": (io.BytesIO(data), name)},
                        content_type="multipart/form-data")
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM materials", one=True)["n"], 0)

    def test_must_change_password_and_lockout(self):
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        sc = self.app.test_client()
        self.login(sc, "A001", accounts["A001"])
        r = sc.get("/s/")
        self.assertIn("/password", r.headers["Location"])  # 임시 비밀번호 상태에선 다른 화면 차단

        bad = self.app.test_client()
        for _ in range(5):
            self.login(bad, "A002", "wrong-password")
        r = self.login(bad, "A002", accounts["A002"])
        self.assertIn("잠겼어요", r.data.decode())

    def test_xss_escaped_and_headers(self):
        self.login(self.c, "teacher", TEACHER_PW)
        self.c.post("/t/classes", data={"name": "<script>alert(1)</script>"})
        r = self.c.get("/t/classes")
        body = r.data.decode()
        self.assertNotIn("<script>alert(1)</script>", body)
        self.assertIn("&lt;script&gt;", body)
        self.assertIn("default-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertEqual(r.headers["Cache-Control"], "no-store")

    def test_footer_operator_and_optional_contact(self):
        page = self.app.test_client().get("/login").data.decode()
        self.assertIn("개인정보 보호책임자 정태혁", page)
        self.assertNotIn("mailto:", page)  # 메일을 넣기 전에는 연락처 줄이 없다
        os.environ["CONTACT_EMAIL"] = "lab@example.com"
        try:
            page = self.app.test_client().get("/login").data.decode()
        finally:
            del os.environ["CONTACT_EMAIL"]
        self.assertIn('href="mailto:lab@example.com"', page)

    def test_openchat_link_for_lost_password(self):
        for path in ("/login", "/"):                         # 첫 화면 입장 칸 아래에도
            self.assertNotIn("비밀번호 분실", self.app.test_client().get(path).data.decode())
            for url, shown in (("https://open.kakao.com/o/abc123", True), ("https://evil.example/o/x", False)):
                with mock.patch.dict(os.environ, {"KAKAO_OPENCHAT_URL": url}):
                    page = self.app.test_client().get(path).data.decode()
                self.assertEqual("비밀번호 분실" in page, shown, (path, url))
                self.assertEqual(f'href="{url}"' in page, shown, (path, url))

    def test_csv_formula_injection_neutralized(self):
        cid = self.setup_class_with_students()
        self.c.post(f"/t/classes/{cid}/students", data={"name": "=HYPERLINK(1)", "student_no": "B1"})
        out = self.c.post(f"/t/classes/{cid}/accounts").data.decode("utf-8-sig")
        self.assertIn("'=HYPERLINK(1)", out)

    def test_open_redirect_blocked(self):
        r = self.c.post("/login?next=//evil.com", data={"username": "teacher", "password": TEACHER_PW})
        self.assertNotIn("evil.com", r.headers["Location"])

    def test_csrf_enforced(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        self.login(self.c, "teacher", TEACHER_PW)  # 토큰 없으므로 거부되어야 함
        self.assertEqual(self.c.get("/t/").status_code, 302)


class FeatureTest(AppTest):
    """질답 개선, 공지 말머리, 강의 영상, 뉴스, 접속 기록, 미니게임."""

    def _students(self):
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        return cid, self.student_client("A001", accounts["A001"]), self.student_client("A002", accounts["A002"])

    def test_question_form_keeps_what_was_written(self):
        _, s1, _ = self._students()
        # 사진 없이 학습질문을 올리면: 등록되지 않지만, 적은 제목·내용은 그대로 돌려주고 사진 칸에 안내
        r = s1.post("/s/questions", data={"title": "개념서 42p 3번", "body": "보기 ㄴ에서 막혔어요", "qtype": "학습질문"})
        page = r.data.decode()
        self.assertEqual(r.status_code, 400)
        self.assertIn('value="개념서 42p 3번"', page)
        self.assertIn("보기 ㄴ에서 막혔어요</textarea>", page)
        self.assertIn("작성한 내용은 그대로 남아 있어요", page)
        self.assertIn('value="학습질문" required data-qtype checked', page)                   # 질문 유형 칩(라디오)이 골라진 채로
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM questions", one=True)["n"], 0)
        # 이어서 사진만 붙여 보내면 등록
        qid = self.ask(s1, "개념서 42p 3번", body="보기 ㄴ에서 막혔어요")
        self.assertIn("보기 ㄴ에서 막혔어요", s1.get(f"/s/questions/{qid}").data.decode())

    def test_followup_keeps_body_on_error(self):
        _, s1, _ = self._students()
        qid = self.ask(s1, "42p 3번")
        self.c.post(f"/t/questions/{qid}", data={"body": "답변"})
        r = s1.post(f"/s/questions/{qid}/followup", data={"body": "추가로 궁금", "image": (io.BytesIO(b"not an image"), "x.gif")},
                    content_type="multipart/form-data")
        self.assertEqual(r.status_code, 400)
        self.assertIn("추가로 궁금</textarea>", r.data.decode())

    def test_week_best_questions(self):
        _, s1, s2 = self._students()
        hot = self.ask(s1, "많이 본 질문")
        self.ask(s1, "덜 본 질문")
        self.assertNotIn("이번 주 많이 본 질문", s2.get("/s/questions").data.decode())
        for _ in range(3):
            s2.get(f"/s/questions/{hot}")          # 같은 사람이 여러 번 봐도 하루 한 번
        s1.get(f"/s/questions/{hot}")              # 작성자 본인은 세지 않음
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM question_views", one=True)["n"], 1)
            uid = query("SELECT id FROM users WHERE role='student' ORDER BY id DESC LIMIT 1", one=True)["id"]
            execute("INSERT INTO question_views (question_id, user_id, day) VALUES (?, ?, date('now','localtime','-1 day'))",
                    (hot, uid))
        page = s2.get("/s/questions").data.decode()
        if date.today().weekday() == 0:   # 월요일이면 어제 본 기록은 지난주
            self.assertNotIn("이번 주 많이 본 질문", page)
        else:
            self.assertIn("이번 주 많이 본 질문", page)
            self.assertIn("조회 2", page)
            self.assertLess(page.index("이번 주 많이 본 질문"), page.index('aria-label="질문 목록"'))

    def test_staff_can_join_rooms_with_caption(self):
        _, s1, _ = self._students()
        ta = self._make_assistant()
        self.assertEqual(ta.get("/s/rooms").status_code, 200)
        self.assertEqual(self.c.get("/s/rooms/sento").status_code, 200)        # 선생님도
        page = ta.get("/s/rooms/sento").data.decode()
        self.assertIn('data-me-name="김조교" data-me-cap="조교"', page)
        r = s1.post("/s/rooms/sento/beat", data={}).get_json()
        tas = [m for m in r["members"] if m.get("cap") == "조교"]
        self.assertEqual((tas[0]["nick"], tas[0]["cap"]), ("김조교", "조교"))
        teacher = [m for m in r["members"] if m.get("cap") == "선생님"]
        self.assertEqual(len(teacher), 1)
        self.assertIn('<span class="cap">조교</span> 김조교', s1.get("/s/rooms/sento").data.decode())
        # 조교도 집중 기록은 남지만, 학생 순위(터줏대감)에는 들지 않는다
        ta.post("/s/rooms/sento/beat", data={"action": "start", "plan": "15"})
        with self.app.app_context():
            execute("UPDATE room_presence SET focus_since = datetime('now', 'localtime', '-30 minutes')")
        self.assertEqual(ta.post("/s/rooms/sento/done", data={"minutes": "15"}).get_json()["minutes"], 15)
        self.assertEqual(ta.get("/s/rooms/rank?place=sento").status_code, 200)
        with self.app.app_context():
            from views.rooms import _ranking, _since
            ta_id = query("SELECT id FROM users WHERE username='ta_kim'", one=True)["id"]
            self.assertNotIn(ta_id, [r["id"] for r in _ranking("sento", _since("week"))])
        # 메뉴에 '소도시 명상'
        self.assertIn("/s/rooms", ta.get("/t/questions").data.decode())

    def test_question_types_and_privacy(self):
        _, s1, s2 = self._students()
        # 학습질문은 사진 필수
        r = s1.post("/s/questions", data={"title": "t", "body": "b", "qtype": "학습질문"})
        self.assertNotIn("/s/questions/", r.headers.get("Location", ""))
        # 행정문의는 사진 없이 가능, 다른 학생에게는 비공개
        qid = self.ask(s1, "등록 확인 부탁", qtype="행정문의", image=False)
        self.assertEqual(s1.get(f"/s/questions/{qid}").status_code, 200)
        self.assertEqual(s2.get(f"/s/questions/{qid}").status_code, 404)
        self.assertNotIn("등록 확인 부탁", s2.get("/s/questions").data.decode())
        self.assertIn("등록 확인 부탁", self.c.get("/t/inquiries").data.decode())
        self.assertNotIn("등록 확인 부탁", self.c.get("/t/questions?status=all").data.decode())      # 질문 탭에는 없다
        self.assertIn("등록 확인 부탁", s1.get("/s/inquiry").data.decode())
        self.assertNotIn("등록 확인 부탁", s1.get("/s/questions?view=mine").data.decode())
        self.assertTrue(s1.get("/s/questions?ask=1&qtype=행정문의").headers["Location"].endswith("/s/inquiry?ask=1"))   # 옛 주소
        self.assertEqual(s1.post("/s/questions", data={"title": "t", "body": "b", "qtype": "행정문의"}).status_code, 400)

    def test_followups_limited_and_reopen(self):
        _, s1, s2 = self._students()
        qid = self.ask(s1, "42p 3번")
        # 답변 전에는 추가 질문 불가
        s1.post(f"/s/questions/{qid}/followup", data={"body": "추가"})
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM followups", one=True)["n"], 0)
        self.c.post(f"/t/questions/{qid}", data={"body": "답변1"})
        # 남의 질문에는 추가 질문 불가
        self.assertEqual(s2.post(f"/s/questions/{qid}/followup", data={"body": "끼어들기"}).status_code, 404)
        for i in range(3):
            s1.post(f"/s/questions/{qid}/followup", data={"body": f"추가{i}"})
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM followups", one=True)["n"], 2)  # 최대 2번
            self.assertEqual(query("SELECT status FROM questions WHERE id=?", (qid,), one=True)["status"], "open")
        page = self.c.get(f"/t/questions/{qid}").data.decode()
        self.assertIn("추가0", page)
        self.assertIn("추가1", page)
        # 답변이 달린 질문은 학생이 지울 수 없음
        self.assertEqual(s1.post(f"/s/questions/{qid}/delete").status_code, 404)

    def test_notice_tags_and_errata(self):
        cid, s1, _ = self._students()
        self.c.post(f"/t/classes/{cid}/notices", data={"tag": "정오", "textbook": "개념서 1권",
                                                      "title": "42p 오타", "body": "3번 보기 수정"})
        self.c.post(f"/t/classes/{cid}/notices", data={"tag": "<script>", "title": "일반", "body": "x"})
        with self.app.app_context():
            tags = {r["tag"] for r in query("SELECT tag FROM notices")}
        self.assertEqual(tags, {"정오", "공지"})  # 허용되지 않은 말머리는 '공지'로
        errata = s1.get("/s/notices?tag=정오").data.decode()
        self.assertIn("개념서 1권", errata)
        self.assertNotIn("일반", errata)

    def test_notice_reads_and_renotify(self):
        cid, s1, s2 = self._students()
        self.c.post(f"/t/classes/{cid}/notices", data={"title": "내일 휴강", "body": "자습 하세요"})
        with self.app.app_context():
            nid = query("SELECT id FROM notices", one=True)["id"]
        s1.get(f"/s/notices/{nid}")
        self.assertNotIn("명 읽음", s1.get(f"/s/notices/{nid}").data.decode())  # 두 번 열어도 한 번만 세고, 읽은 수는 학생에게 보이지 않는다
        page = self.c.get(f"/t/classes/{cid}?tab=notices").data.decode()
        self.assertRegex(page, r"<b>1/\d+명 읽음</b>")                       # 반 인원 중 읽은 수
        from unittest import mock
        from views import notices_job
        with self.app.app_context():
            # 아직 5시간이 안 됨 → 다시 알리지 않음
            self.assertEqual(notices_job.renotify_due(), 0)
            execute("UPDATE notices SET created_at = datetime('now', 'localtime', '-6 hours')")
            with mock.patch("views.pwa.notify_users") as sent:
                self.assertEqual(notices_job.renotify_due(), 1)
                self.assertEqual(notices_job.renotify_due(), 0)               # 한 번만
            sent.assert_called_once()
            readers = {r["user_id"] for r in query("SELECT user_id FROM notice_reads")}
            self.assertTrue(all(u not in readers for u in sent.call_args[0][0]))  # 읽은 학생은 빼고

    def test_video_links_validated_and_expire(self):
        cid, s1, _ = self._students()
        for url in ["javascript:alert(1)", "http://youtu.be/abcdefghijk", "https://evil.example.com/v"]:
            self.c.post(f"/t/classes/{cid}/videos", data={"title": "x", "url": url})
        self.c.post(f"/t/classes/{cid}/videos", data={"title": "지난영상", "url": "https://youtu.be/abcdefghijk",
                                                     "expires_on": "2000-01-01"})
        self.c.post(f"/t/classes/{cid}/videos", data={"title": "원소의 생성",
                                                     "url": "https://www.youtube.com/watch?v=abcdefghijk"})
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM videos", one=True)["n"], 2)
        page = s1.get("/s/videos").data.decode()
        self.assertIn("원소의 생성", page)
        self.assertNotIn("지난영상", page)
        self.assertIn("i.ytimg.com/vi/abcdefghijk", page)

    def test_news_removed(self):
        _, s1, _ = self._students()
        self.assertEqual(self.c.get("/t/news").status_code, 404)
        self.assertNotIn("교육 뉴스", s1.get("/s/").data.decode())

    def test_visit_recorded_once_per_day_and_no_points(self):
        _, s1, _ = self._students()
        for _ in range(3):
            s1.get("/s/")
        with self.app.app_context():
            uid = query("SELECT id FROM users WHERE username='A001'", one=True)["id"]
            self.assertEqual(query("SELECT COUNT(*) n FROM visits WHERE user_id=?", (uid,), one=True)["n"], 1)
            sid = query("SELECT id FROM students WHERE student_no='A001'", one=True)["id"]
        page = self.c.get(f"/t/students/{sid}").data.decode()
        self.assertIn("누적 접속", page)
        self.assertNotIn("포인트", page)
        self.assertEqual(s1.get("/s/points").status_code, 404)              # 포인트 기능 없음
        self.assertEqual(self.c.post(f"/t/students/{sid}/points", data={"amount": "5"}).status_code, 404)

    def test_dna_game_scored_on_server(self):
        _, s1, s2 = self._students()
        start = s1.post("/s/games/dna/start", json={"level": 2}).get_json()
        self.assertEqual(len(start["strand"]), 12)
        self.assertNotIn("answer", start)
        pair = {"A": "T", "T": "A", "G": "C", "C": "G"}
        answer = "".join(pair[b] for b in start["strand"])
        rid = start["round_id"]
        self.assertEqual(s2.post(f"/s/games/dna/{rid}/submit", json={"answer": answer}).status_code, 404)
        res = s1.post(f"/s/games/dna/{rid}/submit", json={"answer": answer}).get_json()
        self.assertEqual(res["correct"], 12)
        self.assertNotIn("points", res)
        # 같은 판은 한 번만 제출
        self.assertEqual(s1.post(f"/s/games/dna/{rid}/submit", json={"answer": answer}).status_code, 409)

    def test_chargaff_questions_are_consistent(self):
        import quiz
        for _ in range(200):
            for item in quiz.chargaff_round():
                self.assertEqual(len(item["choices"]), 4)
                self.assertEqual(len(set(item["choices"])), 4)
                self.assertTrue(0 <= item["answer_index"] < 4)
        _, s1, _ = self._students()
        start = s1.post("/s/games/chargaff/start", json={}).get_json()
        self.assertNotIn("answer_index", str(start))  # 정답은 브라우저로 보내지 않음
        res = s1.post(f"/s/games/chargaff/{start['round_id']}/submit", json={"answers": [0, 0, 0, 0, 0]}).get_json()
        self.assertEqual(res["total"], 5)

    def test_quiz_scored_on_server(self):
        import json as _json
        _, s1, _ = self._students()
        self.assertEqual(s1.post("/s/games/quiz/start", json={"topic": "없는단원"}).status_code, 400)
        for _ in range(3):
            start = s1.post("/s/games/quiz/start", json={"topic": "15"}).get_json()
            self.assertNotIn("answer_index", str(start))
            with self.app.app_context():
                ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (start["round_id"],),
                                        one=True)["answer"])
            res = s1.post(f"/s/games/quiz/{start['round_id']}/submit",
                          json={"answers": [right_pick(a) for a in ans]}).get_json()
            self.assertEqual(res["score"], res["total"])

    def test_quiz_checks_each_question_right_away(self):
        import json as _json
        _, s1, s2 = self._students()
        start = s1.post("/s/games/quiz/start", json={"topic": "15"}).get_json()
        rid = start["round_id"]
        with self.app.app_context():
            ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (rid,), one=True)["answer"])
        # 1번: 맞게 고르면 바로 정답·해설
        r = s1.post(f"/s/games/quiz/{rid}/check", json={"i": 0, "pick": right_pick(ans[0])}).get_json()
        self.assertTrue(r["correct"]); self.assertEqual((r["score"], r["answered"]), (1, 1)); self.assertTrue(r["explanation"])
        # 2번: 틀리면 정답 번호를 알려 주고, 다시 보내도 처음 답이 그대로 (답 바꾸기 불가)
        r = s1.post(f"/s/games/quiz/{rid}/check", json={"i": 1, "pick": wrong_pick(ans[1])}).get_json()
        self.assertFalse(r["correct"]); self.assertEqual(r["answer_index"], ans[1].get("answer_index"))
        r = s1.post(f"/s/games/quiz/{rid}/check", json={"i": 1, "pick": right_pick(ans[1])}).get_json()
        self.assertFalse(r["correct"]); self.assertEqual(r["score"], 1)
        self.assertEqual(s2.post(f"/s/games/quiz/{rid}/check", json={"i": 2, "pick": 0}).status_code, 404)   # 남의 판
        self.assertEqual(s1.post(f"/s/games/quiz/{rid}/check", json={"i": 99, "pick": 0}).status_code, 400)
        for i in range(2, len(ans)):
            s1.post(f"/s/games/quiz/{rid}/check", json={"i": i, "pick": right_pick(ans[i])})
        # 마지막 결과는 서버에 남은 답으로 (화면이 보낸 답을 믿지 않음)
        res = s1.post(f"/s/games/quiz/{rid}/submit", json={"answers": [right_pick(a) for a in ans]}).get_json()
        self.assertEqual(res["score"], len(ans) - 1)

    def test_quiz_content_in_curriculum(self):
        """교과 밖 용어(퓨린·피리미딘·수소 결합·5'·3'·금속 결합)가 문제·해설·화면에 없어야 한다."""
        import quiz
        texts = []
        for _ in range(30):
            for it in quiz.chargaff_round():
                texts += [it["question"], it["explanation"]] + it["choices"]
        import quiz_topics
        def strings(x):
            if isinstance(x, str):
                yield x
            elif isinstance(x, (list, tuple)):
                for y in x:
                    yield from strings(y)
            elif isinstance(x, dict):
                for k, y in x.items():
                    if k != "code":
                        yield from strings(y)
        texts += list(strings(quiz_topics.TOPICS))
        for c in quiz.TOPICS:
            texts += list(strings(quiz.bank_quiz(c)))
        _, s1, _ = self._students()
        texts += [s1.get(u).data.decode() for u in ("/s/games/dna", "/s/games/dna?mode=rna", "/s/games/chargaff")]
        blob = " ".join(texts)
        for bad in ("퓨린", "피리미딘", "수소 결합", "5'", "3'", "금속 결합", "종결 코돈", "산화수"):
            self.assertNotIn(bad, blob, bad)

    def test_rna_transcription_and_new_modes(self):
        import json as _json
        _, s1, _ = self._students()
        st = s1.post("/s/games/dna/start", json={"level": 1, "mode": "rna"}).get_json()
        with self.app.app_context():
            ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (st["round_id"],), one=True)["answer"])
        expect = "".join({"A": "U", "T": "A", "G": "C", "C": "G"}[b] for b in st["strand"])
        self.assertEqual(ans, expect)
        self.assertNotIn("T", ans)
        self.assertEqual(s1.post(f"/s/games/dna/{st['round_id']}/submit", json={"answer": ans}).get_json()["correct"], len(ans))
        # 섞어 풀기 10문제
        mx = s1.post("/s/games/mixed/start", json={}).get_json()
        self.assertEqual(len(mx["questions"]), 10)
        self.assertTrue(all(q.get("tag") for q in mx["questions"]))
        # 짝 맞추기: 처음 틀린 단어는 복습에 모인다
        mt = s1.post("/s/games/vocab/match/start", json={}).get_json()
        self.assertTrue(all(sum(1 for p in st_ if p.get("d")) == 1 for st_ in mt["sets"]))   # 판마다 짝 없는 뜻 하나
        words = [p["w"] for st_ in mt["sets"] for p in st_ if not p.get("d")]
        self.assertEqual(len(words), 20)
        res = s1.post(f"/s/games/vocab/match/{mt['round_id']}/submit", json={"wrong": words[:2] + ["가짜단어"], "seconds": 41.2}).get_json()
        self.assertEqual((res["score"], res["total"]), (18, 20))
        self.assertIn("2<small>단어</small>", s1.get("/s/games/").data.decode())
        # 스피드 O/X: 서버가 다시 채점한다
        for kind in ("sci_speed", "vocab_speed"):
            sp = s1.post(f"/s/games/speed/{kind}/start", json={}).get_json()
            picks = [it["ok"] for it in sp["items"][:7]] + [not sp["items"][7]["ok"]]
            res = s1.post(f"/s/games/speed/{kind}/{sp['round_id']}/submit", json={"picks": picks}).get_json()
            self.assertEqual((res["score"], res["tried"], len(res["missed"])), (7, 8, 1))

    def test_vocab_daily_20_and_review(self):
        import json as _json
        import vocab
        _, s1, s2 = self._students()
        self.assertGreaterEqual(len(vocab.WORDS), 600)
        page = s1.get("/s/games/vocab").data.decode()
        self.assertIn("Day 1", page)
        with self.app.app_context():
            day = query("SELECT * FROM vocab_days", one=True)
        words = _json.loads(day["words"])
        self.assertEqual(len(words), 20)
        self.assertIn(words[0], page)
        self.assertEqual(s1.get("/s/games/vocab").data.decode().count('class="voca-card"'), 20)   # 하루 동안 같은 20개
        start = s1.post("/s/games/vocab/start", json={}).get_json()
        self.assertEqual(len(start["questions"]), 20)
        self.assertNotIn("answer_index", str(start))
        rid = start["round_id"]
        with self.app.app_context():
            ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (rid,), one=True)["answer"])
        right, wrong = right_pick, wrong_pick
        self.assertEqual({a["kind"] for a in ans}, {"mc", "rev", "listen", "ox", "spell"})   # 형식이 섞여 나온다
        for i, a in enumerate(ans):                       # 앞의 3개만 틀리게
            pick = right(a) if i >= 3 else wrong(a)
            r = s1.post(f"/s/games/vocab/{rid}/check", json={"i": i, "pick": pick}).get_json()
            self.assertEqual(r["correct"], i >= 3)
        res = s1.post(f"/s/games/vocab/{rid}/submit", json={}).get_json()
        self.assertEqual(res["score"], 17)
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM vocab_marks", one=True)["n"], 20)
            self.assertEqual(query("SELECT score FROM vocab_days", one=True)["score"], 17)
        hub = s1.get("/s/games/").data.decode()
        self.assertIn("3<small>단어</small>", hub)               # 복습 3개
        # 복습에서 맞히면 빠진다
        rv = s1.post("/s/games/vocab/review/start", json={}).get_json()
        self.assertEqual(len(rv["questions"]), 3)
        with self.app.app_context():
            ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (rv["round_id"],), one=True)["answer"])
        for i, a in enumerate(ans):
            s1.post(f"/s/games/vocab/review/{rv['round_id']}/check", json={"i": i, "pick": right(a)})
        s1.post(f"/s/games/vocab/review/{rv['round_id']}/submit", json={})
        self.assertEqual(s1.post("/s/games/vocab/review/start", json={}).status_code, 400)
        self.assertIn("0<small>단어</small>", s1.get("/s/games/").data.decode())
        # 다른 학생은 자기 Day 1 (같은 순서로 시작)
        self.assertIn("Day 1", s2.get("/s/games/vocab").data.decode())
        self.assertEqual(s2.post(f"/s/games/vocab/{rid}/check", json={"i": 0, "pick": 0}).status_code, 404)

    def test_quiz_hub_shows_categories(self):
        _, s1, _ = self._students()
        hub = s1.get("/s/games/").data.decode()
        for t in ("수능 영단어", "오늘의 20단어", "조합 맞추기", "O/X 스피드"):
            self.assertIn(t, hub)
        sci = s1.get("/s/games/sci").data.decode()
        for t in ("통과 Quiz", "운동과 충돌", "샤가프 법칙", "염기 조합 맞추기", "전사: DNA → RNA", "전 범위 퀴즈", "O/X 스피드"):
            self.assertIn(t, sci)
        nav = s1.get("/s/games/sci").data.decode()
        self.assertIn(">수능 영단어<", nav)
        self.assertIn(">통과 Quiz<", nav)
        self.assertIn('value="15" selected', s1.get("/s/games/quiz?topic=15").data.decode())

    def test_behind_synology_https_proxy(self):
        """시놀로지 리버스 프록시(HTTPS) 뒤에서 CSRF·보안 쿠키·실제 IP 기록이 동작하는지."""
        from unittest import mock
        with mock.patch.dict(os.environ, {"BEHIND_PROXY": "1", "SESSION_COOKIE_SECURE": "1"}):
            app = create_app({"TESTING": True, "DATABASE": os.path.join(self.tmp.name, "p.sqlite3"),
                              "UPLOAD_DIR": os.path.join(self.tmp.name, "up")})
        with app.app_context():
            execute("INSERT INTO users (role, username, password_hash) VALUES ('teacher', 'teacher', ?)",
                    (hash_password(TEACHER_PW),))
        c = app.test_client()
        proxy = {"X-Forwarded-For": "203.0.113.7", "X-Forwarded-Proto": "https",
                 "X-Forwarded-Host": "lms.example.synology.me"}
        base = "http://lms.example.synology.me"
        page = c.get(f"{base}/login", headers=proxy).data.decode()
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        r = c.post(f"{base}/login", headers={**proxy, "Referer": "https://lms.example.synology.me/login"},
                   data={"csrf_token": token, "username": "teacher", "password": TEACHER_PW})
        self.assertEqual(r.status_code, 302)
        self.assertIn("/t/", r.headers["Location"])
        cookie = r.headers.get("Set-Cookie", "")
        self.assertIn("Secure", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("Strict-Transport-Security", r.headers)
        with app.app_context():
            self.assertEqual(query("SELECT ip FROM audit_log WHERE action='login'", one=True)["ip"], "203.0.113.7")
            from db import close_db
            close_db()

    def _make_assistant(self):
        r = self.c.post("/t/staff", data={"display_name": "김조교", "username": "ta_kim"})
        temp = re.findall(r'<span class="secret">([^<]+)</span>', r.data.decode())[1]
        ta = self.app.test_client()
        self.login(ta, "ta_kim", temp)
        ta.post("/password", data={"current": temp, "new": "Assist!2026", "confirm": "Assist!2026"})
        return ta

    def test_assistant_sees_more_but_cannot_manage(self):
        cid, s1, _ = self._students()
        ta = self._make_assistant()
        qid = self.ask(s1, "42p 3번")
        admin_q = self.ask(s1, "등록 문의", qtype="행정문의", image=False)
        with self.app.app_context():
            fid = query("SELECT image_id FROM questions WHERE id=?", (qid,), one=True)["image_id"]
            sid = query("SELECT id FROM students WHERE student_no='A001'", one=True)["id"]
        # 질문답변은 가능 (행정문의 포함), 첨부 사진도 볼 수 있음
        self.assertEqual(ta.get("/t/questions").status_code, 200)
        self.assertEqual(ta.get(f"/t/questions/{admin_q}").status_code, 200)
        self.assertEqual(ta.get(f"/s/file/{fid}").status_code, 200)
        page = ta.get(f"/t/questions/{qid}").data.decode()
        self.assertIn("안녕하세요 :) 김조교 조교예요.", page)                      # 조교 답변 기본 인사말
        self.assertIn("혹여나 더 궁금하신 게 있으시다면 편하게 질문 남겨주세요!", page)
        self.assertNotIn("조교입니다.", self.c.get(f"/t/questions/{qid}").data.decode())   # 선생님 칸은 비어 있음
        ta.post(f"/t/questions/{qid}", data={"body": "조교가 설명할게요"})
        # 학생에게는 '[조교] 김조교 답변' 으로 보임 (본명 앞에 캡션)
        student_view = s1.get(f"/s/questions/{qid}").data.decode()
        self.assertIn('<span class="cap">조교</span> 김조교 답변', student_view)
        # 조교(실장 포함)도 선생님과 같은 화면·일을 한다
        for url in ["/t/", "/t/students", f"/t/students/{sid}", "/t/classes", f"/t/classes/{cid}",
                    "/t/timetable", "/t/rooms", "/t/books", f"/t/students/{sid}/report", "/t/signups"]:
            self.assertEqual(ta.get(url).status_code, 200, url)
        self.assertEqual(ta.get("/t/audit").status_code, 403)                 # 접근 기록은 선생님만 본다
        ta.post("/t/classes", data={"name": "조교가 만든 반"})
        r = ta.post(f"/t/students/{sid}/account")                             # 비밀번호 분실 학생 임시 비밀번호
        self.assertIn("임시 비밀번호", r.data.decode())
        # 영구 삭제와 조교 계정 관리만 선생님 전용
        self.assertEqual(ta.get("/t/staff").status_code, 403)
        page = ta.get(f"/t/students/{sid}").data.decode()
        self.assertNotIn("영구 삭제", page)
        self.assertNotIn("조교 계정", page)
        r = ta.post(f"/t/students/{sid}/delete", data={"confirm_name": "x"}, headers={"Referer": f"http://localhost/t/students/{sid}"})
        self.assertEqual(r.status_code, 302)                                  # 오류 화면 대신 안내하고 돌려보냄
        self.assertIn("선생님만", ta.get(f"/t/students/{sid}").data.decode())
        ta.post("/t/staff", data={"display_name": "x", "username": "ta_x"})
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM users WHERE username='ta_x'", one=True)["n"], 0)
            self.assertIsNotNone(query("SELECT id FROM students WHERE id=?", (sid,), one=True))
            self.assertIsNotNone(query("SELECT id FROM classes WHERE name='조교가 만든 반'", one=True))
        # 학생 화면도 못 씀
        self.assertEqual(ta.get("/s/").status_code, 403)

    def test_dashboard_todo_and_layout(self):
        cid, s1, _ = self._students()
        self.ask(s1, "42p 3번")
        page = self.c.get("/t/").data.decode()
        self.assertIn('class="todo-row"', page)
        self.assertIn("<b>1</b><span>답변 대기 질문</span>", page)
        self.assertIn("Full 모의고사 피드백 대기", page)
        self.assertIn("복습 테스트 첨삭 대기", page)
        main = page.split('<main id="main"', 1)[1].split("</main>", 1)[0]
        self.assertIn("<h2>답변 대기 질문</h2>", main)                             # 본문 카드 안에 질문 목록이 있다
        self.assertIn("담당 반", main)
        self.assertNotIn("실장 TEST반", page.split("담당 반", 1)[0])         # 연습반은 요약 숫자에서 빠진다
        nav = self.c.get("/t/classes").data.decode()
        self.assertIn("복습 테스트<br>평균 정답 수", nav)
        q_page = self.c.get("/t/questions").data.decode()
        self.assertIn("질문 <b>1</b></a>", q_page)                           # 위쪽 탭 옆 대기 수
        self.assertIn("42p 3번", self.c.get("/t/questions?status=all&q=42p").data.decode())   # 제목 검색
        self.assertNotIn("42p 3번", self.c.get("/t/questions?status=all&q=없는문항").data.decode())
        self.assertNotIn("42p 3번", self.c.get("/t/questions?status=all&faq=1").data.decode())

    def test_notice_to_several_classes(self):
        cid = self.setup_class_with_students()
        other = int(self.c.post("/t/classes", data={"name": "B반"}).headers["Location"].rsplit("/", 1)[-1])
        self.assertIn('name="also"', self.c.get(f"/t/classes/{cid}?tab=notices").data.decode())
        self.c.post(f"/t/classes/{cid}/notices", data={"tag": "공지", "title": "4월 휴강", "body": "4/10 · 4/17 · 4/24", "also": [str(other)]})
        with self.app.app_context():
            rows = query("SELECT class_id FROM notices WHERE title = '4월 휴강' ORDER BY class_id")
        self.assertEqual([r["class_id"] for r in rows], sorted([cid, other]))
        with self.app.app_context():
            nid = query("SELECT id FROM notices WHERE class_id = ? AND title = '4월 휴강'", (cid,), one=True)["id"]
        self.c.post(f"/t/notices/{nid}/edit", data={"tag": "공지", "title": "4월 휴강 (수정)", "body": "4/10 · 4/17 · 4/24 토", "siblings": "1"})
        with self.app.app_context():
            titles = [r["title"] for r in query("SELECT title FROM notices WHERE class_id IN (?, ?)", (cid, other))]
        self.assertEqual(titles, ["4월 휴강 (수정)"] * 2)                     # 같이 올린 반도 함께

    def test_student_detail_shows_parent_report_parts(self):
        cid, s1, _ = self._students()
        with self.app.app_context():
            sid = query("SELECT id FROM students WHERE student_no='A001'", one=True)["id"]
        page = self.c.get(f"/t/students/{sid}").data.decode()
        self.assertIn("시험 관리", page)
        self.assertIn("학부모 리포트 코멘트", page)
        self.assertIn("성적 변화", page)

    def test_student_feedback_list(self):
        _, s1, _ = self._students()
        page = s1.get("/s/feedback").data.decode()
        self.assertIn("1:1 관리", page)
        self.assertIn("아직 요청한 첨삭이 없어요", page)

    def test_greeting_password_frame_and_book_code_link(self):
        _, s1, _ = self._students()
        with self.app.app_context():
            execute("UPDATE users SET display_name='정태혁' WHERE username='teacher'")
        self.assertIn("안녕하세요, 정태혁 선생님", self.c.get("/t/").data.decode())   # 아이디 대신 이름
        page = self.c.get("/password").data.decode()
        self.assertIn('class="sheet container"', page)                       # 앱 틀 안에서는 좁은 로그인 틀을 쓰지 않음
        self.assertNotIn('/s/books/register', s1.get("/s/analysis").data.decode())

    def test_assistant_disable_and_username_rules(self):
        self._students()
        ta = self._make_assistant()
        # 학생 수험번호와 겹치는 아이디는 거부
        self.c.post("/t/staff", data={"display_name": "겹침", "username": "A001"})
        self.c.post("/t/staff", data={"display_name": "이상한", "username": "<b>x</b>"})
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM users WHERE role='assistant'", one=True)["n"], 1)
            uid = query("SELECT id FROM users WHERE username='ta_kim'", one=True)["id"]
        self.c.post(f"/t/staff/{uid}/toggle")
        # 사용 중지하면 지금 세션도 끊기고 다시 로그인도 안 됨
        self.assertEqual(ta.get("/t/questions").status_code, 302)
        r = self.login(self.app.test_client(), "ta_kim", "Assist!2026")
        self.assertIn("사용이 중지된 계정", r.data.decode())

    def test_old_database_migrates_to_assistant_role(self):
        import sqlite3

        from db import init_db
        path = os.path.join(self.tmp.name, "old.sqlite3")
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY,
                role TEXT NOT NULL CHECK (role IN ('teacher', 'student')),
                username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                student_id INTEGER, must_change_pw INTEGER NOT NULL DEFAULT 0,
                failed_attempts INTEGER NOT NULL DEFAULT 0, locked_until TEXT, last_login_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')));
            INSERT INTO users (role, username, password_hash) VALUES ('teacher', 'old', 'x');
        """)
        conn.commit()
        conn.close()
        init_db(path)
        conn = sqlite3.connect(path)
        conn.execute("INSERT INTO users (role, username, password_hash) VALUES ('assistant', 'ta', 'x')")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0], 2)
        conn.close()

    def _student_with_uploads(self, no):
        """질문 사진과 추가 질문 사진을 올린 학생을 만든다. (학생 id, 업로드 파일 경로들)"""
        cid = self.setup_class_with_students() if not hasattr(self, "_cid") else self._cid
        self._cid = cid
        self.c.post(f"/t/classes/{cid}/students", data={"name": "삭제대상", "student_no": no})
        with self.app.app_context():
            sid = query("SELECT id FROM students WHERE student_no=?", (no,), one=True)["id"]
        page = self.c.post(f"/t/students/{sid}/account").data.decode()
        temp = re.findall(r'<span class="secret">([^<]+)</span>', page)[1]
        s = self.student_client(no, temp)
        qid = self.ask(s, "사진 질문")
        self.c.post(f"/t/questions/{qid}", data={"body": "답변"})
        s.post(f"/s/questions/{qid}/followup", data={"body": "추가", "image": (io.BytesIO(PNG), "f.png")},
               content_type="multipart/form-data")
        with self.app.app_context():
            files = [r["stored_name"] for r in query("SELECT stored_name FROM files ORDER BY id DESC LIMIT 2")]
        return sid, qid, [os.path.join(self.app.config["UPLOAD_DIR"], f) for f in files]

    def test_delete_account_of_student_with_uploads_keeps_records(self):
        sid, qid, paths = self._student_with_uploads("D1")
        self.assertEqual(self.c.post(f"/t/students/{sid}/account/delete").status_code, 302)
        with self.app.app_context():
            self.assertIsNone(query("SELECT 1 FROM users WHERE student_id=?", (sid,), one=True))
            self.assertIsNotNone(query("SELECT 1 FROM questions WHERE id=?", (qid,), one=True))
        self.assertTrue(all(os.path.exists(p) for p in paths))  # 학습 기록과 사진은 유지
        # 다시 발급해도 정상
        self.assertEqual(self.c.post(f"/t/students/{sid}/account").status_code, 200)

    def test_deactivate_student_with_uploads_blocks_login(self):
        sid, _, _ = self._student_with_uploads("D2")
        r = self.c.post(f"/t/students/{sid}/edit", data={"name": "삭제대상", "student_no": "D2",
                                                        "class_id": str(self._cid)})
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            self.assertEqual(query("SELECT active FROM students WHERE id=?", (sid,), one=True)["active"], 0)
            self.assertIsNone(query("SELECT 1 FROM users WHERE student_id=?", (sid,), one=True))
        self.assertEqual(self.login(self.app.test_client(), "D2", "Student!2026").status_code, 200)  # 로그인 실패 화면

    def test_hard_delete_erases_all_uploads(self):
        sid, qid, paths = self._student_with_uploads("D3")
        self.assertTrue(all(os.path.exists(p) for p in paths))
        self.assertEqual(self.c.post(f"/t/students/{sid}/delete", data={"confirm_name": "삭제대상"}).status_code, 302)
        with self.app.app_context():
            self.assertIsNone(query("SELECT 1 FROM students WHERE id=?", (sid,), one=True))
            self.assertIsNone(query("SELECT 1 FROM users WHERE student_id=?", (sid,), one=True))
            self.assertIsNone(query("SELECT 1 FROM questions WHERE id=?", (qid,), one=True))
            self.assertEqual(query("SELECT COUNT(*) n FROM files", one=True)["n"], 0)
        self.assertFalse(any(os.path.exists(p) for p in paths))  # 디스크에서도 삭제

    def test_old_database_files_table_migrates(self):
        import sqlite3

        from db import init_db
        path = os.path.join(self.tmp.name, "oldfiles.sqlite3")
        conn = sqlite3.connect(path)
        conn.executescript("""
            CREATE TABLE users (id INTEGER PRIMARY KEY,
                role TEXT NOT NULL CHECK (role IN ('teacher', 'assistant', 'student')),
                username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL, student_id INTEGER);
            INSERT INTO users (id, role, username, password_hash) VALUES (1, 'teacher', 't', 'x');
            CREATE TABLE files (id INTEGER PRIMARY KEY, stored_name TEXT NOT NULL UNIQUE,
                original_name TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL,
                owner_id INTEGER NOT NULL REFERENCES users(id),
                created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')));
            INSERT INTO files (id, stored_name, original_name, mime, size, owner_id) VALUES (7, 's', 'a.png', 'image/png', 1, 1);
        """)
        conn.commit()
        conn.close()
        init_db(path)
        init_db(path)  # 두 번 실행해도 안전
        conn = sqlite3.connect(path)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("DELETE FROM users WHERE id = 1")
        self.assertEqual(conn.execute("SELECT id, owner_id FROM files").fetchall(), [(7, None)])
        self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
        conn.close()

    def _signup(self, client, code, name="박지민", no="S100", pw="Signup!2026", consent="1", parent="1"):
        return client.post("/signup", data={"track": "재종", "code": code, "name": name, "student_no": no,
                                            "password": pw, "confirm": pw, "consent": consent, "consent_parent": parent})

    def _codes(self, cid, n=3):
        self.c.post(f"/t/classes/{cid}/codes", data={"action": "generate", "count": str(n)})
        with self.app.app_context():
            return [r["code"] for r in query("SELECT code FROM student_codes WHERE class_id=? ORDER BY id", (cid,))]

    def test_signup_with_personal_code(self):
        cid = self.setup_class_with_students()
        codes = self._codes(cid)
        self.assertEqual(len(codes), 3)
        self.assertEqual(len(codes[0]), 6); self.assertTrue(codes[0].startswith("27") and codes[0].isdigit())
        anon = self.app.test_client()
        # 틀린 코드, 동의 안 함 → 거부
        self.assertIn("학생코드가 맞지", self._signup(anon, "WRONGCODE1").data.decode())
        self._signup(anon, codes[0], consent="")
        self.assertIn("학부모 안내에 동의해야", self._signup(anon, codes[0], parent="").data.decode())   # 학부모 안내 동의도 필수
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM users WHERE role='student' AND username='S100'", one=True)["n"], 0)
        # 소문자·띄어쓰기·하이픈 섞어 입력해도 받아주고, 승인 없이 바로 가입 + 로그인
        messy = codes[0].lower()[:5] + "-" + codes[0].lower()[5:]
        r = self._signup(anon, messy)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(anon.get("/s/").status_code, 200)
        with self.app.app_context():
            u = query("SELECT * FROM users WHERE username='S100'", one=True)
            self.assertIsNotNone(u["nickname"])
            self.assertEqual(query("SELECT class_id FROM students WHERE id=?", (u["student_id"],), one=True)["class_id"], cid)
            row = query("SELECT * FROM student_codes WHERE code=?", (codes[0],), one=True)
            self.assertEqual(row["student_id"], u["student_id"])
        # 같은 코드는 다시 못 씀, 같은 아이디도 못 씀
        used = self._signup(self.app.test_client(), codes[0], no="S101").data.decode()
        self.assertIn("이미 가입에 사용한 코드", used)
        self.assertNotIn("카카오톡 오픈채팅</a>으로 알려", used)
        with mock.patch.dict(os.environ, {"KAKAO_OPENCHAT_URL": "https://open.kakao.com/o/abc123"}):
            used = self._signup(self.app.test_client(), codes[0], no="S101").data.decode()
        self.assertIn("카카오톡 오픈채팅</a>으로 알려", used)  # 로그인 전이라 행정문의 게시판 대신
        self.assertIn("이미 사용 중인 아이디", self._signup(self.app.test_client(), codes[1], no="S100").data.decode())
        # 선생님 화면: 코드 목록에 가입한 학생, CSV 받기
        page = self.c.get(f"/t/classes/{cid}").data.decode()
        self.assertIn(codes[0], page)
        self.assertIn("박지민", page)
        csvdata = self.c.get(f"/t/classes/{cid}/codes.csv").data.decode("utf-8-sig")
        self.assertIn("코드,메모,가입한 학생,아이디", csvdata)
        self.assertIn(codes[1], csvdata)
        # 붙여넣기 등록 (메모, 중복, 잘못된 줄)
        self.c.post(f"/t/classes/{cid}/codes", data={"action": "paste", "codes": "ab12-cd34-ef, 3번\nAB12CD34EF\n!!\n" + codes[2]})
        with self.app.app_context():
            r = query("SELECT * FROM student_codes WHERE code='AB12CD34EF'", one=True)
            self.assertEqual(r["memo"], "3번")
            self.assertEqual(query("SELECT COUNT(*) n FROM student_codes", one=True)["n"], 4)
        # 안 쓴 코드만 지워진다
        with self.app.app_context():
            ids = [str(r["id"]) for r in query("SELECT id FROM student_codes")]
        self.c.post(f"/t/classes/{cid}/codes", data={"action": "delete", "ids": ids})
        with self.app.app_context():
            self.assertEqual([r["code"] for r in query("SELECT code FROM student_codes")], [codes[0]])
        # 조교는 코드를 볼 수 있지만 만들 수는 없다 (가입 화면 문구: 아이디)
        self.assertIn("영문과 숫자 3~30자", self.app.test_client().get("/signup?track=재종").data.decode())

    def test_signup_google_is_optional(self):
        """Google 확인 없이 코드와 비밀번호만으로 가입된다(앱 안에서는 Google 로그인이 막힌다). 먼저 Google 을 거치면 계정에 연결된다."""
        cid = self.setup_class_with_students()
        c1, c2 = self._codes(cid, 2)
        ident = {"sub": "g-777", "email": "jimin@example.com", "email_verified": True}
        with mock.patch.dict(os.environ, {"GOOGLE_CLIENT_ID": "cid", "GOOGLE_CLIENT_SECRET": "sec"}),                 mock.patch("google_auth.fetch_identity", return_value=ident):
            plain = self.app.test_client()
            self.assertIn('name="student_no"', plain.get("/signup?track=재종").data.decode())
            self.assertEqual(self._signup(plain, c1, no="S200").status_code, 302)          # Google 없이 바로 가입
            with self.app.app_context():
                self.assertIsNone(query("SELECT google_sub FROM users WHERE username='S200'", one=True)["google_sub"])
            anon = self.app.test_client()
            r = anon.get("/auth/google/start?mode=signup")
            state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
            self.assertTrue(anon.get(f"/auth/google/callback?state={state}&code=x").headers["Location"].endswith("/signup"))
            self.assertIn("jimin@example.com", anon.get("/signup?track=재종").data.decode())
            self.assertEqual(self._signup(anon, c2).status_code, 302)
            with self.app.app_context():
                u = query("SELECT * FROM users WHERE username='S100'", one=True)
                self.assertEqual((u["google_sub"], u["google_email"]), ("g-777", "jimin@example.com"))
            fresh = self.app.test_client()
            r = fresh.get("/auth/google/start?mode=login")
            state = re.search(r"state=([^&]+)", r.headers["Location"]).group(1)
            r = fresh.get(f"/auth/google/callback?state={state}&code=x")
            self.assertTrue(r.headers["Location"].endswith("/s/"))

    def test_signup_links_to_existing_roster(self):
        cid = self.setup_class_with_students()  # 명단에 A001 김민수 (계정 없음)
        code = self._codes(cid, 1)[0]
        self._signup(self.app.test_client(), code, name="김민수", no="A001")
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM students WHERE student_no='A001'", one=True)["n"], 1)
            sid = query("SELECT student_id FROM users WHERE username='A001'", one=True)["student_id"]
            self.assertEqual(query("SELECT name FROM students WHERE id=?", (sid,), one=True)["name"], "김민수")

    def test_signup_rate_limited(self):
        anon = self.app.test_client()
        codes = [self._signup(anon, "BADCODE1", no=f"X{i}").status_code for i in range(201)]
        self.assertNotIn(429, codes[:200])                                     # 학원 와이파이 한 주소로 여러 학생이 가입한다
        self.assertEqual(codes[200], 429)

    # ---------- 보안 점검(2026-11-29) 수정마다 하나씩 ----------

    def test_signup_roster_needs_same_name(self):
        """A2: 명단에 미리 있는 아이디는 이름이 같아야 이어진다. 같은 반 학생이 남의 명단을 차지하지 못한다."""
        cid = self.setup_class_with_students()  # 명단에 A001 김민수 (계정 없음)
        code = self._codes(cid, 1)[0]
        r = self._signup(self.app.test_client(), code, name="박지민", no="A001")
        self.assertIn("명단의 이름과 달라요", r.data.decode())
        with self.app.app_context():
            self.assertIsNone(query("SELECT 1 FROM users WHERE username='A001'", one=True))
            self.assertIsNone(query("SELECT student_id FROM student_codes WHERE code=?", (code,), one=True)["student_id"])
        self.assertEqual(self._signup(self.app.test_client(), code, name="김 민수", no="A001").status_code, 302)  # 띄어쓰기는 봐준다

    def test_staff_session_ends_on_logout_and_password_change(self):
        """A3: 복사된 선생님 쿠키는 로그아웃, 비밀번호 변경, 8시간 경과 뒤에 죽는다. 로그인만으로는 다른 기기가 끊기지 않는다."""
        a, b = self.app.test_client(), self.app.test_client()
        self.login(a, "teacher", TEACHER_PW)
        self.login(b, "teacher", TEACHER_PW)
        self.assertEqual(a.get("/t/classes").status_code, 200)       # 두 기기 동시 사용
        new_pw = "N3w!teacher-pw"
        a.post("/password", data={"current": TEACHER_PW, "new": new_pw, "confirm": new_pw})
        self.assertEqual(a.get("/t/classes").status_code, 200)       # 바꾼 기기는 남는다
        self.assertEqual(b.get("/t/classes").status_code, 302)       # 다른 기기는 끊긴다
        self.login(b, "teacher", new_pw)
        a.post("/logout")
        self.assertEqual(b.get("/t/classes").status_code, 302)       # 로그아웃하면 복사된 쿠키도 죽는다
        self.login(b, "teacher", new_pw)
        with b.session_transaction() as sess:
            sess["login_at"] = "2026-01-01T00:00:00"
        self.assertEqual(b.get("/t/classes").status_code, 302)       # 로그인한 지 8시간이 지나면 다시 로그인

    def test_login_limit_skips_successes(self):
        """A6: 같은 IP(학원 와이파이)에서 성공한 로그인은 제한에 세지 않는다. 틀린 시도는 그대로 센다."""
        for _ in range(25):
            self.assertEqual(self.login(self.app.test_client(), "teacher", TEACHER_PW).status_code, 302)
        codes = [self.login(self.app.test_client(), "nobody", "wrong-password").status_code for _ in range(21)]
        self.assertEqual(codes[-1], 429)

    def test_proxy_headers_reach_app_through_waitress(self):
        """A6: 프록시 뒤에서 접속 IP 와 https 여부가 앱까지 온다. waitress 기본값은 프록시 헤더를 지우므로 시작 스크립트가 꺼야 한다."""
        import threading
        import urllib.request
        from unittest import mock
        import waitress
        from waitress.adjustments import Adjustments
        from flask import request
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "docker-entrypoint.sh"), encoding="utf-8") as fh:
            flag = re.search(r'PROXY="(--[a-z-]+)"', fh.read()).group(1)
        kw, _ = Adjustments.parse_args([flag, "--call", "app:create_app"])
        d = tempfile.mkdtemp()
        with mock.patch.dict(os.environ, {"BEHIND_PROXY": "1"}):
            app = create_app({"TESTING": True, "DATABASE": os.path.join(d, "t.sqlite3"), "UPLOAD_DIR": os.path.join(d, "up")})
        app.add_url_rule("/__ip", view_func=lambda: f"{request.remote_addr} {request.url_root}")
        srv = waitress.create_server(app, host="127.0.0.1", port=0, clear_untrusted_proxy_headers=kw["clear_untrusted_proxy_headers"])
        threading.Thread(target=srv.run, daemon=True).start()
        try:
            req = urllib.request.Request(f"http://127.0.0.1:{srv.effective_port}/__ip", headers={
                "X-Forwarded-For": "203.0.113.9", "X-Forwarded-Proto": "https", "X-Forwarded-Host": "thedulab.com"})
            with urllib.request.urlopen(req, timeout=10) as r:
                self.assertEqual(r.read().decode(), "203.0.113.9 https://thedulab.com/")
        finally:
            srv.close()

    def test_password_confirm_locks_after_five_wrong(self):
        """훔친 세션으로 현재 비밀번호를 대입하지 못한다: 다섯 번 틀리면 15분 동안 맞는 비밀번호도 받지 않는다."""
        c = self.app.test_client()
        self.login(c, "teacher", TEACHER_PW)
        new_pw = "Changed!2026pw"
        for _ in range(5):
            self.assertIn("현재 비밀번호가 달라요", c.post("/password", data={"current": "wrong-guess-1", "new": new_pw, "confirm": new_pw}).data.decode())
        r = c.post("/password", data={"current": TEACHER_PW, "new": new_pw, "confirm": new_pw})
        self.assertIn("15분 뒤에 다시 해 주세요", r.data.decode())
        self.assertEqual(self.login(self.app.test_client(), "teacher", TEACHER_PW).status_code, 302)   # 비밀번호는 그대로

    def test_signup_and_erase_limits_are_separate(self):
        """학원 와이파이 한 주소에서 여러 학생이 가입해도 막히지 않게 가입은 시간당 200번, 삭제 요청은 10번."""
        from views import auth
        self.assertEqual(auth._LIMITS["signup"], (3600, 200))
        self.assertEqual(auth._LIMITS["erase"], (3600, 10))
        c = self.app.test_client()
        for _ in range(10):
            c.post("/account-deletion", data={"name": "없는학생", "student_no": "X1"})
        r = c.post("/account-deletion", data={"name": "없는학생", "student_no": "X1"}, follow_redirects=True)
        self.assertIn("요청이 너무 많아요", r.data.decode())
        self.assertNotEqual(c.post("/signup", data={}).status_code, 429)        # 삭제 요청을 다 써도 가입은 열려 있다

    def test_questions_per_day_limit(self):
        """한 학생이 하루에 올리는 글은 50개까지 (학습질문, 학습상담, 행정문의 합계)."""
        from views import student
        cid = self.setup_class_with_students()
        s1 = self.student_client("A001", self.issue_accounts(cid)["A001"])
        with self.app.app_context():
            sid = query("SELECT id FROM students WHERE student_no='A001'", one=True)["id"]
            for i in range(student.QUESTIONS_PER_DAY - 1):
                execute("INSERT INTO questions (student_id, title, body, qtype) VALUES (?, ?, '본문', '행정문의')", (sid, f"글{i}"))
        self.ask(s1, "쉰 번째", qtype="행정문의", image=False)
        r = s1.post("/s/inquiry", data={"title": "쉰한 번째", "body": "본문"})
        self.assertIn("질문은 하루 50개까지 올릴 수 있어요.", r.data.decode())
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM questions", one=True)["n"], 50)

    def test_audit_log_teacher_only_and_three_years(self):
        """접근 기록은 선생님만 보고, 3년이 지난 줄은 지운다."""
        import security
        self.login(self.c, "teacher", TEACHER_PW)
        page = self.c.get("/t/audit")
        self.assertEqual(page.status_code, 200)
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", page.data.decode(), flags=re.S)
        self.assertIsNone(re.search(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}", text))    # 화면 글에 ISO 시각이 없다
        with self.app.test_request_context():
            execute("INSERT INTO audit_log (username, action, created_at) VALUES ('old', 'login', datetime('now', 'localtime', '-3 years', '-1 day'))")
            execute("INSERT INTO audit_log (username, action, created_at) VALUES ('kept', 'login', datetime('now', 'localtime', '-3 years', '+1 day'))")
            security.purge_deleted()
            names = {r["username"] for r in query("SELECT username FROM audit_log")}
        self.assertNotIn("old", names)
        self.assertIn("kept", names)

    def _totp(self, secret, shift=0):
        import security, time
        return security.totp_at(secret, int(time.time()) // security.TOTP_STEP + shift)

    def _turn_on_2fa(self, c):
        """강사 계정에서 2단계 인증을 켜고 비밀 값을 돌려준다. 시험 도중 30초 칸이 넘어가지 않게 시계를 세운다."""
        import time
        from unittest import mock
        frozen = mock.patch("time.time", return_value=time.time())
        frozen.start()
        self.addCleanup(frozen.stop)
        self.login(c, "teacher", TEACHER_PW)
        self.assertEqual(c.post("/account/2fa", data={"do": "start", "password": "wrong-guess-1"}).status_code, 302)
        self.assertNotIn("설정 키", c.get("/account/2fa", follow_redirects=True).data.decode())   # 비밀번호가 틀리면 시작되지 않는다
        c.post("/account/2fa", data={"do": "start", "password": TEACHER_PW})
        secret = re.search(r"<code>([A-Z2-7 ]+)</code>", c.get("/account/2fa").data.decode()).group(1).replace(" ", "")
        c.post("/account/2fa", data={"do": "on", "code": "000000" if self._totp(secret) != "000000" else "111111"})
        with self.app.app_context():
            self.assertIsNone(query("SELECT totp_enc FROM users WHERE username='teacher'", one=True)["totp_enc"])   # 틀린 번호로는 켜지지 않는다
        c.post("/account/2fa", data={"do": "on", "code": self._totp(secret)})
        with self.app.app_context():
            enc = query("SELECT totp_enc FROM users WHERE username='teacher'", one=True)["totp_enc"]
        self.assertTrue(enc)
        self.assertNotIn(secret, enc)                                           # 비밀 값은 암호화해 둔다
        return secret

    def test_totp_matches_rfc6238(self):
        import base64, security
        secret = base64.b32encode(b"12345678901234567890").decode()
        self.assertEqual(security.totp_at(secret, 1), "287082")                 # RFC 6238 부록 B (T=59, 뒤 여섯 자리)
        self.assertEqual(security.totp_at(secret, 37037036), "081804")          # T=1111111109
        self.assertIsNone(security.totp_match("이건 키가 아님", "123456"))

    def test_two_factor_login(self):
        """2단계 인증을 켠 강사는 비밀번호만으로 들어오지 못하고, 쓴 번호는 다시 못 쓴다."""
        secret = self._turn_on_2fa(self.app.test_client())
        c = self.app.test_client()
        r = self.login(c, "teacher", TEACHER_PW)
        self.assertTrue(r.headers["Location"].endswith("/login/code"))
        self.assertEqual(c.get("/t/").status_code, 302)                         # 번호를 넣기 전에는 로그인된 것이 아니다
        self.assertIn("인증 번호가 달라요", c.post("/login/code", data={"code": "12"}).data.decode())
        self.assertIn("인증 번호가 달라요", c.post("/login/code", data={"code": self._totp(secret)}).data.decode())   # 켤 때 쓴 번호는 다시 못 쓴다
        r = c.post("/login/code", data={"code": self._totp(secret, 1)})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(c.get("/t/").status_code, 200)
        # 끄기: 비밀번호와 새 번호가 모두 맞아야 한다
        c.post("/account/2fa", data={"do": "off", "password": TEACHER_PW, "code": self._totp(secret, 1)})   # 방금 쓴 번호
        with self.app.app_context():
            self.assertTrue(query("SELECT totp_enc FROM users WHERE username='teacher'", one=True)["totp_enc"])
            execute("UPDATE users SET totp_last = 0 WHERE username='teacher'")
        c.post("/account/2fa", data={"do": "off", "password": TEACHER_PW, "code": self._totp(secret)})
        with self.app.app_context():
            self.assertIsNone(query("SELECT totp_enc FROM users WHERE username='teacher'", one=True)["totp_enc"])
            acts = {r["action"] for r in query("SELECT action FROM audit_log")}
        self.assertLessEqual({"two_factor_on", "two_factor_off"}, acts)
        self.assertEqual(self.login(self.app.test_client(), "teacher", TEACHER_PW).headers["Location"], "/t/")

    def test_two_factor_wrong_codes_lock_account(self):
        """인증 번호를 다섯 번 틀리면 계정이 잠긴다 (여섯 자리 번호를 대입하지 못하게)."""
        secret = self._turn_on_2fa(self.app.test_client())
        c = self.app.test_client()
        self.login(c, "teacher", TEACHER_PW)
        for _ in range(4):
            self.assertEqual(c.post("/login/code", data={"code": "000001"}).status_code, 200)
        r = c.post("/login/code", data={"code": "000001"})
        self.assertTrue(r.headers["Location"].endswith("/login"))
        with self.app.app_context():
            self.assertTrue(query("SELECT locked_until FROM users WHERE username='teacher'", one=True)["locked_until"])
        self.assertEqual(c.get("/login/code").status_code, 302)                 # 번호를 기다리던 상태도 끝난다

    def test_two_factor_is_for_teacher_only_and_resettable(self):
        cid = self.setup_class_with_students()
        s1 = self.student_client("A001", self.issue_accounts(cid)["A001"])
        self.assertEqual(s1.get("/account/2fa").status_code, 403)
        self.assertNotIn("2단계 인증", s1.get("/password").data.decode())
        self.assertIn("2단계 인증", self.c.get("/password").data.decode())

    def test_xlsx_parser_is_hardened(self):
        """엑셀 올리기는 defusedxml 로 읽는다 (XML 폭탄 차단). requirements 에서 빠지면 실패한다."""
        import openpyxl.xml
        self.assertTrue(openpyxl.xml.DEFUSEDXML)
        self.assertIn("defusedxml==", open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "requirements.txt"), encoding="utf-8").read())

    def test_hidden_question_photo_closed(self):
        """B2: 숨김 처리된 학습질문의 사진은 다른 학생에게 열리지 않는다. 글쓴이에게는 열린다."""
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        a, b = self.student_client("A001", accounts["A001"]), self.student_client("A002", accounts["A002"])
        a.post("/s/questions", data={"title": "사진", "body": "본문", "qtype": "학습질문",
                                     "image": (io.BytesIO(PNG), "q.png")}, content_type="multipart/form-data")
        with self.app.app_context():
            q = query("SELECT id, image_id FROM questions ORDER BY id DESC LIMIT 1", one=True)
            fid = q["image_id"] or query("SELECT file_id FROM question_images WHERE question_id = ?", (q["id"],), one=True)["file_id"]
        self.assertEqual(b.get(f"/s/file/{fid}?inline=1").status_code, 200)
        with self.app.app_context():
            execute("UPDATE questions SET hidden = 1 WHERE id = ?", (q["id"],))
        self.assertEqual(b.get(f"/s/file/{fid}?inline=1").status_code, 404)
        self.assertEqual(a.get(f"/s/file/{fid}?inline=1").status_code, 200)

    def test_photo_location_removed(self):
        """B1: 올린 사진은 다시 저장되어 촬영 위치(EXIF)가 빠지고, 방향은 적용된다. 사진이 아닌 내용은 거른다."""
        from PIL import Image
        cid = self.setup_class_with_students()
        accounts = self.issue_accounts(cid)
        s = self.student_client("A001", accounts["A001"])
        exif = Image.Exif()
        exif[0x0112] = 6                                           # 옆으로 누운 사진
        exif[0x8825] = {1: "N", 2: (37.0, 30.0, 0.0), 3: "E", 4: (127.0, 0.0, 0.0)}   # GPS
        buf = io.BytesIO()
        Image.new("RGB", (40, 20), "white").save(buf, "JPEG", exif=exif)
        self.assertIn(b"Exif", buf.getvalue())
        r = s.post("/s/questions", data={"title": "사진", "body": "본문", "qtype": "학습질문",
                                         "image": (io.BytesIO(buf.getvalue()), "q.jpg")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        with self.app.app_context():
            stored = query("SELECT stored_name FROM files ORDER BY id DESC LIMIT 1", one=True)["stored_name"]
        with open(os.path.join(self.app.config["UPLOAD_DIR"], stored), "rb") as fh:
            saved = fh.read()
        self.assertNotIn(b"Exif", saved)
        img = Image.open(io.BytesIO(saved))
        self.assertEqual(len(img.getexif()), 0)
        self.assertEqual(img.size, (20, 40))
        with self.app.app_context():
            n = query("SELECT COUNT(*) n FROM files", one=True)["n"]
        s.post("/s/questions", data={"title": "가짜", "body": "본문", "qtype": "학습질문",
                                     "image": (io.BytesIO(b"\xff\xd8\xff" + b"<script>" * 20), "x.jpg")},
               content_type="multipart/form-data")
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) n FROM files", one=True)["n"], n)

    def test_wrong_key_does_not_overwrite_contacts(self):
        """D2: 암호화 키가 틀린 채로 학생 정보를 저장해도 원래 연락처 암호문이 남는다."""
        from cryptography.fernet import Fernet
        from security import DECRYPT_FAILED
        cid = self.setup_class_with_students()
        with self.app.app_context():
            st = query("SELECT * FROM students WHERE student_no='A001'", one=True)
        good = self.app.config["FIELD_ENCRYPTION_KEY"]
        self.app.config["FIELD_ENCRYPTION_KEY"] = Fernet.generate_key()
        try:
            self.assertIn(DECRYPT_FAILED, self.c.get(f"/t/students/{st['id']}").data.decode())
            self.c.post(f"/t/students/{st['id']}/edit", data={
                "class_id": cid, "name": "김민수", "student_no": "A001", "active": "1",
                "phone": DECRYPT_FAILED, "memo": DECRYPT_FAILED, "parent_phone": ""})
        finally:
            self.app.config["FIELD_ENCRYPTION_KEY"] = good
        with self.app.app_context():
            after = query("SELECT * FROM students WHERE id=?", (st["id"],), one=True)
        self.assertEqual((after["phone_enc"], after["memo_enc"]), (st["phone_enc"], st["memo_enc"]))
        self.assertIn("010-1111-2222", self.c.get(f"/t/students/{st['id']}").data.decode())

    def test_keys_from_environment_make_no_env_file(self):
        """D1: 키를 환경 변수로 받은 서버는 instance/.env 를 만들지 않는다 (키와 DB를 같은 폴더에 두지 않게)."""
        import app as app_module
        path = os.path.join(self.tmp.name, "no", ".env")
        with mock.patch.object(app_module, "ENV_PATH", path), mock.patch.object(app_module, "INSTANCE_DIR", self.tmp.name):
            app_module._ensure_secrets()        # 테스트 실행 중에는 두 키가 이미 환경 변수에 있다
        self.assertFalse(os.path.exists(path))

    def test_quiz_bank_has_enough_questions(self):
        """TOPIC 01~34 모두 8문제 한 판이 나오고, 형식이 섞이며, ㄱㄴㄷ 정답이 진술과 맞는다."""
        import quiz
        import quiz_topics as qt
        self.assertEqual([t["code"] for t in qt.TOPICS], [f"{i:02d}" for i in range(1, 35)])
        for t in qt.TOPICS:
            self.assertGreaterEqual(len(t["tf"]), 7, t["code"])
            self.assertTrue(any(s[1] for s in t["tf"]) and any(not s[1] for s in t["tf"]), t["code"])
            for _, bins, pool, _ in t.get("sort", []):
                self.assertEqual({b for _, b in pool}, set(range(len(bins))))
                self.assertEqual(len({x for x, _ in pool}), len(pool))
            for q, ch, ans, _ in t.get("mc", []):
                self.assertEqual(len(set(ch)), len(ch)); self.assertTrue(0 <= ans < len(ch))
        for _ in range(20):
            for code in quiz.TOPICS:
                items = quiz.bank_quiz(code)
                self.assertEqual(len(items), 10)
                self.assertGreaterEqual(len({it["kind"] for it in items}), 3, code)
                for it in items:
                    if "choices" in it:
                        self.assertEqual(len(set(it["choices"])), len(it["choices"]))
                    if it["kind"] == "pick":
                        right = {"ㄱㄴㄷ"[i] for i, line in enumerate(it["lines"])
                                 for s in qt.BY_CODE[code]["tf"] if s[0] == line and s[1]}
                        self.assertEqual(set(it["choices"][it["answer_index"]].replace(", ", "")), right)
                    if it["kind"] == "order":
                        self.assertEqual(sorted(it["answer_list"]), list(range(len(it["items"]))))
                    if it["kind"] == "sort":
                        self.assertEqual(set(it["answer_list"]), set(range(len(it["bins"]))))
        sp = quiz.speed_items()
        self.assertEqual(len(sp), 40)
        self.assertTrue(all(isinstance(x["ok"], bool) for x in sp))

    def test_quiz_prefers_unseen_and_wrong(self):
        """다시 풀면 처음 보는 진술이 먼저 나오고, 전에 틀린 진술은 다시 나올 확률이 높다."""
        import json as _json
        import quiz
        _, s1, _ = self._students()
        seen_right, seen_wrong = set(), set()
        for _ in range(1):                       # 진술 31개 중 한 판에 약 12개를 쓰므로, 한 판 뒤에는 처음 보는 진술이 충분하다
            st = s1.post("/s/games/quiz/start", json={"topic": "08"}).get_json()
            with self.app.app_context():
                ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (st["round_id"],), one=True)["answer"])
            for i, a in enumerate(ans):
                wrong = a["kind"] == "tf" and i % 2 == 0
                s1.post(f"/s/games/quiz/{st['round_id']}/check", json={"i": i, "pick": wrong_pick(a) if wrong else right_pick(a)})
                (seen_wrong if wrong else seen_right).update(quiz.statements_of(a))
        st = s1.post("/s/games/quiz/start", json={"topic": "08"}).get_json()
        with self.app.app_context():
            ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (st["round_id"],), one=True)["answer"])
        now = {x for a in ans for x in quiz.statements_of(a)}
        self.assertLessEqual(len(now & (seen_right - seen_wrong)), 3)        # 맞힌 진술은 거의 다시 안 나온다
        self.assertGreater(len(now - seen_right - seen_wrong), 5)            # 대부분 처음 보는 진술

    def test_quiz_new_kinds(self):
        """O/X·ㄱㄴㄷ·분류·순서·계산: 정답 검사, 잘못된 형식 거부, 범위별 섞어 풀기."""
        import json as _json
        _, s1, _ = self._students()
        page = s1.get("/s/games/sci").data.decode()
        self.assertIn("전자기 유도와 발전", page); self.assertNotIn("통합과학 1", page)
        for t in ("중화 반응", "산화 환원", "전자 배치", "샤가프 법칙"):
            self.assertIn(t, page)
        for part in ("all", "all"):
            start = s1.post("/s/games/mixed/start", json={}).get_json()
            self.assertNotIn("answer_list", str(start)); self.assertNotIn("answer_num", str(start)); self.assertNotIn("answer_index", str(start))
            rid = start["round_id"]
            with self.app.app_context():
                ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (rid,), one=True)["answer"])
            for i, a in enumerate(ans):
                if a["kind"] in ("sort", "order"):
                    self.assertEqual(s1.post(f"/s/games/mixed/{rid}/check", json={"i": i, "pick": [99]}).status_code, 400)
                if a["kind"] == "num":
                    self.assertEqual(s1.post(f"/s/games/mixed/{rid}/check", json={"i": i, "pick": 3}).status_code, 400)
                r = s1.post(f"/s/games/mixed/{rid}/check", json={"i": i, "pick": right_pick(a) if i % 2 else wrong_pick(a)}).get_json()
                self.assertEqual(r["correct"], bool(i % 2), a)
            res = s1.post(f"/s/games/mixed/{rid}/submit", json={}).get_json()
            self.assertEqual(res["score"], 5)

    def test_topic_games(self):
        """중화 반응 · 산화 환원 · 전자 배치: 서버 채점, 한 번만 채점, 잘못된 입력 거부."""
        import json as _json
        import sci_games
        self.assertEqual(sci_games.shells_of(17), [2, 8, 7]); self.assertEqual(sci_games.shells_of(20), [2, 8, 8, 2])
        _, s1, s2 = self._students()
        for game in ("neutral", "redox", "shell"):
            self.assertEqual(s1.get(f"/s/games/play/{game}").status_code, 200)
            st = s1.post(f"/s/games/play/{game}/start", json={}).get_json()
            rid = st["round_id"]
            self.assertNotIn("answer", str(st)); self.assertNotIn("ml\": ", str(st))
            with self.app.app_context():
                ans = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (rid,), one=True)["answer"])
            right = {"neutral": lambda a: a["ml"], "redox": lambda a: a[a["ask"]],
                     "shell": lambda a: a["shells"]}[game]
            wrong = {"neutral": lambda a: a["ml"] + 5, "redox": lambda a: a["red" if a["ask"] == "ox" else "ox"],
                     "shell": lambda a: [1] + a["shells"][1:]}[game]
            self.assertEqual(s1.post(f"/s/games/play/{game}/{rid}/check", json={"i": 0, "pick": "x"}).status_code, 400)
            self.assertEqual(s2.post(f"/s/games/play/{game}/{rid}/check", json={"i": 0, "pick": right(ans[0])}).status_code, 404)
            for i, a in enumerate(ans):
                r = s1.post(f"/s/games/play/{game}/{rid}/check", json={"i": i, "pick": right(a) if i else wrong(a)}).get_json()
                self.assertEqual(r["correct"], i > 0, (game, a))
            again = s1.post(f"/s/games/play/{game}/{rid}/check", json={"i": 0, "pick": right(ans[0])}).get_json()
            self.assertFalse(again["correct"])                       # 처음 답이 그대로
            res = s1.post(f"/s/games/play/{game}/{rid}/submit", json={}).get_json()
            self.assertEqual((res["score"], res["total"]), (len(ans) - 1, len(ans)))
        r = s1.post("/s/games/play/neutral/start", json={}).get_json()
        stg = r["stages"][0]
        with self.app.app_context():
            a = _json.loads(query("SELECT answer FROM game_rounds WHERE id=?", (r["round_id"],), one=True)["answer"])[0]
        self.assertEqual(a["ml"] // stg["unit"] * stg["oh"], stg["h"])      # 완전 중화: OH⁻ 수 = H⁺ 수
        self.assertEqual(s1.get("/s/games/play/nope").status_code, 404)


# FeatureTest 는 AppTest 의 도우미만 쓰고, AppTest 의 테스트는 다시 돌리지 않는다
for _name in [n for n in vars(AppTest) if n.startswith("test_")]:
    setattr(FeatureTest, _name, None)


if __name__ == "__main__":
    unittest.main()
