"""센드엠(sendm.co.kr) 문자 발송. 연동정의서 v3.5 (https://sendm.co.kr/guide/api-integration).

환경 변수 셋이 모두 있어야 켜진다: SENDM_USER_ID(회원 아이디), SENDM_API_KEY(인증키), SENDM_CALLER(센드엠에 등록한 발신번호).
없으면 화면에 발송 단추가 나오지 않고 복사와 엑셀만 쓴다. 데모사이트에는 넣지 않는다.
건당 요금(2026-11 기준, VAT 포함): 단문 11원, 장문 33원. 미리 충전한 코인에서 빠진다.
"""
import json
import os
import sqlite3
import threading
import urllib.request

URL = "https://api.sendm.co.kr/v2/sms/send"
KEYS = ("SENDM_USER_ID", "SENDM_API_KEY", "SENDM_CALLER")


def ready():
    return all(os.environ.get(k, "").strip() for k in KEYS)


def _post(body, request_id):                       # 테스트에서 바꿔 끼운다
    req = urllib.request.Request(URL, data=json.dumps(body, ensure_ascii=False).encode(), method="POST", headers={
        "Content-Type": "application/json; charset=utf-8", "user-id": os.environ["SENDM_USER_ID"].strip(),
        "api-key": os.environ["SENDM_API_KEY"].strip(), "request-id": request_id})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def send(phone, text, request_id):
    """한 명에게 보낸다. (접수됨, msgId, 설명). 접수는 통신사 전달 성공이 아니다.
    request_id 가 같으면 센드엠이 24시간 안의 중복 발송을 막는다."""
    nbytes = sum(2 if ord(c) > 127 else 1 for c in text)
    phone = "#".join(p for p in ("".join(ch for ch in x if ch.isdigit()) for x in str(phone).split("#")) if p)   # 여러 명은 # 로 잇는다 (한 번에 1,000명까지)
    body = {"callerNo": os.environ["SENDM_CALLER"].strip(), "message": text, "receiveNos": phone,
            "smsType": "LMS" if nbytes > 90 else "SMS", "adYn": "N"}
    try:
        d = _post(body, request_id)
    except Exception as e:  # noqa: BLE001 - 연결 실패도 기록으로 남긴다
        return False, None, type(e).__name__
    code = str(d.get("code"))
    return code == "0", (d.get("data") or {}).get("msgId"), "" if code == "0" else f"{code} {str(d.get('message', ''))[:80]}"


def _run(jobs, db_path):
    # 센드엠 규칙: 응답을 받은 뒤 다음 요청을 보낸다 (동시에 여러 요청 금지)
    for j in jobs:
        ok, msg_id, note = send(j["phone"], j["text"], j["request_id"])
        conn = sqlite3.connect(db_path, timeout=15)
        conn.executemany("INSERT INTO sms_log (mock_id, student_id, kind, ok, msg_id, note, by_user) VALUES (?, ?, ?, ?, ?, ?, ?)",
                         [(j["mock_id"], sid, j["kind"], int(ok), str(msg_id or ""), note, j["by_user"])
                          for sid in (j.get("student_ids") or [j["student_id"]])])
        conn.commit()
        conn.close()


def dispatch(jobs, db_path, wait=False):
    """jobs: [{phone, text, request_id, mock_id, student_id 또는 student_ids, kind, by_user}]. 요청을 막지 않도록 뒤에서 보낸다."""
    if not jobs or not ready():
        return
    if wait:
        return _run(jobs, db_path)
    threading.Thread(target=_run, args=(jobs, db_path), daemon=True, name="sendm").start()
