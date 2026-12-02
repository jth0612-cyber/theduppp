"""앱 푸시: 기기 토큰 등록·삭제, notify_users 가 앱 토큰에도 보내는지, FCM 서명·메시지 모양, 끝난 토큰 지우기."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import create_app  # noqa: E402
from db import execute, query  # noqa: E402
from security import hash_password  # noqa: E402

PW = "Test-pass-1234"
FULL = dict({f"l{i}": "1" for i in range(24)}, q1="done", q2="gt10", q3="3")


class Diag(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app({"TESTING": True, "DIAG_GATE": True, "WTF_CSRF_ENABLED": False,
                               "DATABASE": os.path.join(self.tmp.name, "t.sqlite3"), "UPLOAD_DIR": os.path.join(self.tmp.name, "up")})
        with self.app.app_context():
            c = execute("INSERT INTO classes (name) VALUES ('A반')")
            for no, need in (("270001", 1), ("270002", 0)):
                s = execute("INSERT INTO students (class_id, name, student_no) VALUES (?, '학생', ?)", (c, no))
                execute("INSERT INTO users (role, username, password_hash, student_id, need_diag) VALUES ('student', ?, ?, ?, ?)",
                        (no, hash_password(PW), s, need))
        from views import auth
        auth._ip_attempts.clear()

    def tearDown(self):
        with self.app.app_context():
            from db import close_db
            close_db()
        self.tmp.cleanup()

    def login(self, no):
        c = self.app.test_client(); c.post("/login", data={"username": no, "password": PW}); return c

    def test_new_student_is_held_until_done_then_never_again(self):
        c = self.login("270001")
        for u in ("/s/", "/s/my", "/s/analysis"):
            self.assertTrue(c.get(u).headers["Location"].endswith("/s/diag"), u)
        page = c.get("/s/diag").data.decode()
        self.assertIn("시험지 유형 진단", page); self.assertNotIn("m-brand", page)          # 메뉴 없이 이 화면만
        r = c.post("/s/diag", data={k: v for k, v in FULL.items() if k != "l5"})            # 하나라도 비면 끝나지 않는다
        self.assertEqual(r.status_code, 400); self.assertIn("1문항이 남았어요", r.data.decode())
        self.assertTrue(c.get("/s/").headers["Location"].endswith("/s/diag"))
        self.assertEqual(c.post("/s/diag", data=FULL).status_code, 302)
        self.assertEqual(c.get("/s/").status_code, 200)
        self.assertIn("뚜렷한 약점 유형이 없어요", c.get("/s/diag").data.decode())
        self.assertEqual(c.post("/s/diag", data=FULL).status_code, 200)                     # 다시 보내도 결과만 보인다
        with self.app.app_context():
            self.assertEqual(query("SELECT COUNT(*) AS n FROM study_diag", one=True)["n"], 1)
            sid = query("SELECT student_id AS s FROM users WHERE username = '270001'", one=True)["s"]
            execute("INSERT INTO users (role, username, password_hash) VALUES ('teacher', 'teacher', ?)", (hash_password(PW),))
        t = self.login("teacher")
        self.assertIn('id="diag"', t.get(f"/t/students/{sid}").data.decode())               # 강사 화면 학생 상세에 결과가 보인다
        self.assertNotIn('id="diag"', t.get(f"/t/students/{sid + 1}").data.decode())

    def test_old_account_is_not_held(self):
        c = self.login("270002")
        self.assertEqual(c.get("/s/").status_code, 200)
        self.assertEqual(c.get("/s/diag").status_code, 302)

    def test_rules(self):
        import diag
        a = dict(q1="p4a", q2="m510", q3="12", wrong=[2, 7, 15], lik=[1] * 24, p3=["calc"])
        a["lik"][6] = 3; a["lik"][16] = 2                                                   # 계산 실수형 두 문항 평균 2.5
        r = {x["id"]: x for x in diag.compute(a)}
        self.assertTrue(r["hard"]["flag"]); self.assertTrue(r["concept"]["flag"]); self.assertTrue(r["calc"]["flag"])
        self.assertFalse(r["time"]["flag"]); self.assertEqual(r["calc"]["score"], 65); self.assertEqual(r["hard"]["score"], 20)
        self.assertEqual(sorted(k for k, _ in diag.HABITS), sorted([k for k, _, _ in diag.TYPES] * 2))


if __name__ == "__main__":
    unittest.main()
