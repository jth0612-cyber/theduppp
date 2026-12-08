"""SQLite 연결과 스키마. 모든 쿼리는 파라미터 바인딩(?)만 사용한다."""
import sqlite3

from flask import current_app, g

# role: teacher(강사), assistant(조교: 질문답변만), student(학생)
USERS_COLUMNS = """
    id              INTEGER PRIMARY KEY,
    role            TEXT NOT NULL CHECK (role IN ('teacher', 'assistant', 'student')),
    username        TEXT NOT NULL UNIQUE,
    nickname        TEXT,
    display_name    TEXT NOT NULL DEFAULT '',
    password_hash   TEXT NOT NULL,
    student_id      INTEGER REFERENCES students(id) ON DELETE CASCADE,
    must_change_pw  INTEGER NOT NULL DEFAULT 0,
    disabled        INTEGER NOT NULL DEFAULT 0,
    failed_attempts INTEGER NOT NULL DEFAULT 0,
    locked_until    TEXT,
    last_login_at   TEXT,
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
"""

# 소유자 계정이 지워져도 파일은 남는다 (학습 기록 유지. 파일 자체는 학생 영구 삭제 때 지움)
FILES_COLUMNS = """
    id            INTEGER PRIMARY KEY,
    stored_name   TEXT NOT NULL UNIQUE,
    original_name TEXT NOT NULL,
    mime          TEXT NOT NULL,
    size          INTEGER NOT NULL,
    owner_id      INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
"""

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS users (""" + USERS_COLUMNS + """);

CREATE TABLE IF NOT EXISTS classes (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    archived    INTEGER NOT NULL DEFAULT 0,
    join_code   TEXT,
    join_open   INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- phone_enc / memo_enc 는 Fernet 으로 암호화된 값
CREATE TABLE IF NOT EXISTS students (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    student_no  TEXT NOT NULL UNIQUE,
    target      TEXT NOT NULL DEFAULT '',
    phone_enc   TEXT,
    memo_enc    TEXT,
    active      INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_students_class ON students(class_id);
CREATE INDEX IF NOT EXISTS idx_students_name ON students(name);

CREATE TABLE IF NOT EXISTS exams (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    subject     TEXT NOT NULL DEFAULT '',
    exam_date   TEXT NOT NULL,
    max_score   REAL NOT NULL DEFAULT 50,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_exams_class ON exams(class_id);

CREATE TABLE IF NOT EXISTS scores (
    id          INTEGER PRIMARY KEY,
    exam_id     INTEGER NOT NULL REFERENCES exams(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    score       REAL NOT NULL,
    UNIQUE (exam_id, student_id)
);
CREATE INDEX IF NOT EXISTS idx_scores_student ON scores(student_id);

-- 학습/상담 메모 (본문 암호화)
CREATE TABLE IF NOT EXISTS notes (
    id          INTEGER PRIMARY KEY,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    category    TEXT NOT NULL DEFAULT '학습',
    body_enc    TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_notes_student ON notes(student_id);

CREATE TABLE IF NOT EXISTS questions (
    id          INTEGER PRIMARY KEY,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    image_id    INTEGER REFERENCES files(id) ON DELETE SET NULL,
    qtype       TEXT NOT NULL DEFAULT '학습질문',
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'answered')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_questions_status ON questions(status);

CREATE TABLE IF NOT EXISTS casts (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    video_url   TEXT NOT NULL DEFAULT '',
    pinned      INTEGER NOT NULL DEFAULT 0,
    author_id   INTEGER REFERENCES users(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at  TEXT
);

-- 통과 Quiz 학습 진도 초기화: 이 시각 이후에 푼 기록만 진도에 센다
CREATE TABLE IF NOT EXISTS quiz_resets (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic       TEXT NOT NULL,
    reset_at    TEXT NOT NULL,
    PRIMARY KEY (user_id, topic)
);

-- 시험지 첨삭: 학생이 복테·모의 시험지(풀이가 적힌 것)를 사진으로 올리고, 조교가 틀린 문항마다 오답 유형·메모를 단다
CREATE TABLE IF NOT EXISTS exam_papers (
    id           INTEGER PRIMARY KEY,
    mock_id      INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    student_id   INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    note         TEXT NOT NULL DEFAULT '',
    status       TEXT NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'done')),
    comment      TEXT NOT NULL DEFAULT '',
    submitted_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    reviewed_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    reviewed_at  TEXT,
    UNIQUE (mock_id, student_id)
);
CREATE TABLE IF NOT EXISTS exam_paper_files (
    id          INTEGER PRIMARY KEY,
    paper_id    INTEGER NOT NULL REFERENCES exam_papers(id) ON DELETE CASCADE,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    pos         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_exam_paper_files_file ON exam_paper_files(file_id);
CREATE TABLE IF NOT EXISTS exam_paper_marks (
    paper_id    INTEGER NOT NULL REFERENCES exam_papers(id) ON DELETE CASCADE,
    item_no     INTEGER NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    memo        TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (paper_id, item_no)
);
-- 수업 기록: 반별 날짜·주제·수업 노트 사진
CREATE TABLE IF NOT EXISTS lessons (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    created_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS lesson_files (
    id          INTEGER PRIMARY KEY,
    lesson_id   INTEGER NOT NULL REFERENCES lessons(id) ON DELETE CASCADE,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    pos         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_lesson_files_file ON lesson_files(file_id);

-- 복테·모의고사 채점 결과 (OMR 엑셀에서). 학생 계정이 없어도 학생DB 기준으로 저장한다 (학부모 문자용)
-- answers: 문항마다 '1'~'5' 고른 번호, 'R' 맞음(고른 번호 기록 없음), '0' 틀림(무응답·두 개 마킹·기록 없음)
CREATE TABLE IF NOT EXISTS exam_results (
    id          INTEGER PRIMARY KEY,
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    answers     TEXT NOT NULL,
    score       REAL NOT NULL,
    file_score  TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (mock_id, student_id)
);
-- 채점 파일에 없던 학생을 결시로 확인한 기록 (확인하면 '누락 학생'에서 빠진다)
CREATE TABLE IF NOT EXISTS exam_absent (
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL DEFAULT 'absent',      -- absent 결시 / makeup 보강 예정(다른 반 수업에서 본 뒤 결과가 올라오면 끝)
    by_id       INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (mock_id, student_id)
);
-- OMR 엑셀 올린 기록: 줄마다 처리 결과를 남겨 고친 뒤 다시 올릴 수 있게
CREATE TABLE IF NOT EXISTS omr_uploads (
    id          INTEGER PRIMARY KEY,
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    by_id       INTEGER REFERENCES users(id) ON DELETE SET NULL,
    filename    TEXT NOT NULL DEFAULT '',
    summary     TEXT NOT NULL DEFAULT '',
    rows        TEXT NOT NULL DEFAULT '[]',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 복테·모의고사 1:1 첨삭: 학생이 회차마다 풀이 사진을 올리고 강사·조교가 답한다
CREATE TABLE IF NOT EXISTS feedback_threads (
    id          INTEGER PRIMARY KEY,
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status      TEXT NOT NULL DEFAULT 'wait' CHECK (status IN ('wait', 'done')),
    staff_id    INTEGER REFERENCES users(id) ON DELETE SET NULL,
    unread      INTEGER NOT NULL DEFAULT 0,   -- 학생이 아직 안 읽은 답변이 있으면 1
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (mock_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_threads(status, updated_at);
CREATE TABLE IF NOT EXISTS feedback_msgs (
    id          INTEGER PRIMARY KEY,
    thread_id   INTEGER NOT NULL REFERENCES feedback_threads(id) ON DELETE CASCADE,
    author_id   INTEGER REFERENCES users(id) ON DELETE SET NULL,
    body        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_feedback_msgs_thread ON feedback_msgs(thread_id);
CREATE TABLE IF NOT EXISTS feedback_images (
    id          INTEGER PRIMARY KEY,
    msg_id      INTEGER NOT NULL REFERENCES feedback_msgs(id) ON DELETE CASCADE,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    pos         INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_feedback_images_file ON feedback_images(file_id);

CREATE TABLE IF NOT EXISTS question_images (
    id           INTEGER PRIMARY KEY,
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    file_id      INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    pos          INTEGER NOT NULL DEFAULT 2
);
CREATE INDEX IF NOT EXISTS idx_question_images ON question_images(question_id);

CREATE TABLE IF NOT EXISTS answers (
    id           INTEGER PRIMARY KEY,
    question_id  INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    author_id    INTEGER NOT NULL REFERENCES users(id),
    body         TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS notices (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    tag         TEXT NOT NULL DEFAULT '공지',
    textbook    TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 업로드 파일은 웹 루트 밖(instance/uploads)에 무작위 이름으로 저장
CREATE TABLE IF NOT EXISTS files (""" + FILES_COLUMNS + """);

CREATE TABLE IF NOT EXISTS materials (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    file_id     INTEGER NOT NULL REFERENCES files(id),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 답변 뒤 학생의 추가 질문 (작성자는 질문한 학생)
CREATE TABLE IF NOT EXISTS followups (
    id          INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    image_id    INTEGER REFERENCES files(id) ON DELETE SET NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_followups_question ON followups(question_id);

-- 강의 영상은 파일을 직접 올리지 않고 외부(유튜브 일부공개 등) 링크 + 만료일로 관리
CREATE TABLE IF NOT EXISTS videos (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    duration    TEXT NOT NULL DEFAULT '',
    expires_on  TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 학생 접속일 (출석 관리용이 아니라 학생 본인의 학습 연속 기록용)
CREATE TABLE IF NOT EXISTS visits (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);

-- 미니게임 한 판. 정답(answer)은 서버에만 두고 채점도 서버에서 한다
CREATE TABLE IF NOT EXISTS game_rounds (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    game        TEXT NOT NULL,
    topic       TEXT NOT NULL DEFAULT '',
    payload     TEXT NOT NULL,
    answer      TEXT NOT NULL,
    score       INTEGER,
    total       INTEGER,
    started_at  TEXT NOT NULL,
    finished_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_game_rounds_user ON game_rounds(user_id, started_at);

CREATE TABLE IF NOT EXISTS news (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    source      TEXT NOT NULL DEFAULT '',
    summary     TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 학생 회원가입 신청. 선생님이 승인하면 students/users 로 옮기고 이 행은 지운다
CREATE TABLE IF NOT EXISTS signup_requests (
    id            INTEGER PRIMARY KEY,
    class_id      INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    name          TEXT NOT NULL,
    student_no    TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    consent_at    TEXT NOT NULL,
    ip            TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TABLE IF NOT EXISTS audit_log (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER,
    username    TEXT,
    action      TEXT NOT NULL,
    target      TEXT NOT NULL DEFAULT '',
    ip          TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_log(created_at);
-- 학부모 문자 발송 기록 (sendm.py). 번호와 본문은 남기지 않는다
CREATE TABLE IF NOT EXISTS sms_log (
    id          INTEGER PRIMARY KEY,
    mock_id     INTEGER NOT NULL,
    student_id  INTEGER NOT NULL,
    kind        TEXT NOT NULL,
    ok          INTEGER NOT NULL,
    msg_id      TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    by_user     INTEGER,
    sent_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_sms_log_mock ON sms_log(mock_id, kind, student_id);
-- 학부모 전체 문자 (views/teacher.py parent_sms). 받은 학생은 sms_log 에 mock_id 0, kind 'b<id>' 로 남는다
CREATE TABLE IF NOT EXISTS sms_blast (
    id          INTEGER PRIMARY KEY,
    body        TEXT NOT NULL,
    n           INTEGER NOT NULL,
    by_user     INTEGER,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- ---------- 교재 분석실 ----------
-- 교재 (이용 기간이 끝나면 분석실을 볼 수 없다)
CREATE TABLE IF NOT EXISTS books (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    subject     TEXT NOT NULL DEFAULT '',
    expires_on  TEXT NOT NULL,
    is_free     INTEGER NOT NULL DEFAULT 0,
    notice      TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 교재 인증 코드. max_uses 가 NULL 이면 여러 명이 쓰는 배포 코드
CREATE TABLE IF NOT EXISTS book_codes (
    id          INTEGER PRIMARY KEY,
    book_id     INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    code        TEXT NOT NULL UNIQUE,
    max_uses    INTEGER,
    uses        INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_book_codes_book ON book_codes(book_id);

CREATE TABLE IF NOT EXISTS user_books (
    user_id       INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    book_id       INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    code_id       INTEGER REFERENCES book_codes(id) ON DELETE SET NULL,
    registered_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (user_id, book_id)
);

-- 교재의 회차(모의고사). answer_key / points 는 JSON 배열, 서버에만 둔다
CREATE TABLE IF NOT EXISTS mocks (
    id          INTEGER PRIMARY KEY,
    book_id     INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
    round_no    INTEGER NOT NULL,
    title       TEXT NOT NULL DEFAULT '',
    n_items     INTEGER NOT NULL,
    full_score  REAL NOT NULL,
    answer_key  TEXT NOT NULL,
    points      TEXT NOT NULL,
    open        INTEGER NOT NULL DEFAULT 1,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (book_id, round_no)
);

-- 가채점 제출. mode: answers(답안 입력) / score(점수만 입력). 답안이 다 차야 score 가 생긴다
CREATE TABLE IF NOT EXISTS mock_entries (
    id          INTEGER PRIMARY KEY,
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mode        TEXT NOT NULL CHECK (mode IN ('answers', 'score')),
    answers     TEXT NOT NULL DEFAULT '',
    score       REAL,
    updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (mock_id, user_id)
);

-- ---------- 공부 도구 ----------
-- 오답 노트: 모의고사에서 틀린 문항의 복습 상태와 틀린 이유
CREATE TABLE IF NOT EXISTS wrong_notes (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    item_no     INTEGER NOT NULL,
    reason      TEXT NOT NULL DEFAULT '',
    memo        TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT,
    reasons     TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, mock_id, item_no)
);

-- 회차별 오답 체크의 마지막 물음: 맞혔지만 확신이 없던 문항, 찍어서 맞힌 문항 (번호를 쉼표로)
CREATE TABLE IF NOT EXISTS wrong_checks (
    user_id  INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    mock_id  INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    unsure   TEXT NOT NULL DEFAULT '',
    guess    TEXT NOT NULL DEFAULT '',
    done_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (user_id, mock_id)
);

-- 통합과학 기본 설문 (basic.py): 새로 가입한 학생이 맨 처음 한 번 답한다. onsite = 1 이면 현장 강의에서 종이로 냈다고 한 학생
CREATE TABLE IF NOT EXISTS study_basic (
    user_id  INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    answers  TEXT NOT NULL,
    onsite   INTEGER NOT NULL DEFAULT 0,
    done_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 시험지 유형 진단 (diag.py): 새로 가입한 학생이 처음 한 번 답한다. 답과 판정 결과를 JSON 으로
CREATE TABLE IF NOT EXISTS study_diag (
    user_id  INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    answers  TEXT NOT NULL,
    result   TEXT NOT NULL,
    done_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 개념 카드 묶음과 카드, 학생별 표시(known/unsure)
CREATE TABLE IF NOT EXISTS decks (
    id          INTEGER PRIMARY KEY,
    title       TEXT NOT NULL,
    unit        TEXT NOT NULL DEFAULT '',
    class_id    INTEGER REFERENCES classes(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS cards (
    id          INTEGER PRIMARY KEY,
    deck_id     INTEGER NOT NULL REFERENCES decks(id) ON DELETE CASCADE,
    front       TEXT NOT NULL,
    back        TEXT NOT NULL,
    pos         INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_cards_deck ON cards(deck_id);
CREATE TABLE IF NOT EXISTS card_marks (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    card_id     INTEGER NOT NULL REFERENCES cards(id) ON DELETE CASCADE,
    status      TEXT NOT NULL CHECK (status IN ('known', 'unsure')),
    updated_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (user_id, card_id)
);

-- 반별 주간 시간표, 사이트 설정(수능일 등)
CREATE TABLE IF NOT EXISTS timetable (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    weekday     INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    starts      TEXT NOT NULL,
    ends        TEXT NOT NULL,
    title       TEXT NOT NULL,
    room        TEXT NOT NULL DEFAULT ''
);
-- 학생 개별 가입 코드: 행정 시스템에서 반마다 뽑은 난수 코드를 학생마다 하나씩. 가입하면 그 학생에 묶인다
CREATE TABLE IF NOT EXISTS student_codes (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    code        TEXT NOT NULL UNIQUE,
    memo        TEXT NOT NULL DEFAULT '',
    student_id  INTEGER REFERENCES students(id) ON DELETE SET NULL,
    used_at     TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_student_codes_class ON student_codes(class_id);
-- 미니 Quiz · 영단어: 날마다 20개 (하루 한 묶음) + 단어별 맞힘·틀림
CREATE TABLE IF NOT EXISTS vocab_days (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    day_no      INTEGER NOT NULL,
    words       TEXT NOT NULL,
    score       INTEGER,
    total       INTEGER,
    done_at     TEXT,
    UNIQUE (user_id, day)
);
CREATE TABLE IF NOT EXISTS vocab_marks (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    word        TEXT NOT NULL,
    n_right     INTEGER NOT NULL DEFAULT 0,
    n_wrong     INTEGER NOT NULL DEFAULT 0,
    last        TEXT,
    PRIMARY KEY (user_id, word)
);
-- 휴강 기간. class_id 가 NULL 이면 모든 반
CREATE TABLE IF NOT EXISTS class_breaks (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER REFERENCES classes(id) ON DELETE CASCADE,
    starts      TEXT NOT NULL,
    ends        TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- ---------- 수업 일정 ----------
-- 진도 그룹: 진도를 같이 나가는 반 묶음 (단과 / 재종 따로). 한 반은 그룹 하나 (classes.group_id)
CREATE TABLE IF NOT EXISTS course_groups (
    id          INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    track       TEXT NOT NULL DEFAULT '재종',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
-- 주차: 기본 토~금. 날짜는 직접 바꿀 수 있다. off = 휴강 주 (단과 중간·기말)
CREATE TABLE IF NOT EXISTS group_weeks (
    id          INTEGER PRIMARY KEY,
    group_id    INTEGER NOT NULL REFERENCES course_groups(id) ON DELETE CASCADE,
    week_no     INTEGER NOT NULL,
    starts      TEXT NOT NULL,
    ends        TEXT NOT NULL,
    topic       TEXT NOT NULL DEFAULT '',
    note        TEXT NOT NULL DEFAULT '',
    off         INTEGER NOT NULL DEFAULT 0,
    review_round INTEGER,
    mock_round  INTEGER,
    UNIQUE (group_id, week_no)
);
-- 배부 교재 (프레이밍·릴리즈포인트·로직빌드·스퀴즈·시퀀스·필기노트 …). 복테·모의고사(books)와 다르다
CREATE TABLE IF NOT EXISTS handouts (
    id          INTEGER PRIMARY KEY,
    kind        TEXT NOT NULL,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (kind, title)
);
-- 교재 한 권은 기본으로 한 주차에 배정 (그 주 모든 수업에)
CREATE TABLE IF NOT EXISTS week_handouts (
    week_id     INTEGER NOT NULL REFERENCES group_weeks(id) ON DELETE CASCADE,
    handout_id  INTEGER NOT NULL REFERENCES handouts(id) ON DELETE CASCADE,
    PRIMARY KEY (week_id, handout_id)
);
-- 수업 칸 = 반 × 주차 × 시간표 칸. 날짜는 주차 안에서 그 요일
CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY,
    week_id     INTEGER NOT NULL REFERENCES group_weeks(id) ON DELETE CASCADE,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    slot_id     INTEGER NOT NULL REFERENCES timetable(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT '수업' CHECK (status IN ('수업', '휴강', '보강')),
    note        TEXT NOT NULL DEFAULT '',
    UNIQUE (week_id, slot_id)
);
-- 주차 교재에서 이 수업만 빼거나(drop) 이 수업에만 넣기(add)
CREATE TABLE IF NOT EXISTS session_handouts (
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    handout_id  INTEGER NOT NULL REFERENCES handouts(id) ON DELETE CASCADE,
    mode        TEXT NOT NULL CHECK (mode IN ('add', 'drop')),
    PRIMARY KEY (session_id, handout_id)
);
-- 수업 칸별 수강 명단·출석. 명단 = 그 반 재원생 + guest(다른 반에서 와서 들은 학생). 교재는 출석(지각·조퇴 포함)한 학생에게만 배부
CREATE TABLE IF NOT EXISTS session_students (
    session_id  INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    state       TEXT NOT NULL DEFAULT '' CHECK (state IN ('', '출석', '지각', '조퇴', '결석', '다른 반')),
    guest       INTEGER NOT NULL DEFAULT 0,
    src         TEXT NOT NULL DEFAULT '',          -- '시트' = 조교 시스템 출결에서 채운 값 (손으로 고치면 '')
    PRIMARY KEY (session_id, student_id)
);
-- 학생이 직접 만드는 시간표 (에브리타임처럼, 한 사람에 하나)
CREATE TABLE IF NOT EXISTS my_timetable (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    weekday     INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    starts      TEXT NOT NULL,
    ends        TEXT NOT NULL,
    title       TEXT NOT NULL,
    room        TEXT NOT NULL DEFAULT '',
    tone        INTEGER NOT NULL DEFAULT 2,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_my_timetable_user ON my_timetable(user_id, weekday, starts);
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);

-- 과제와 제출
CREATE TABLE IF NOT EXISTS assignments (
    id          INTEGER PRIMARY KEY,
    class_id    INTEGER NOT NULL REFERENCES classes(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    body        TEXT NOT NULL DEFAULT '',
    due_on      TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS submissions (
    id            INTEGER PRIMARY KEY,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    student_id    INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    file_id       INTEGER REFERENCES files(id) ON DELETE SET NULL,
    note          TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT 'submitted' CHECK (status IN ('submitted', 'checked', 'redo')),
    comment       TEXT NOT NULL DEFAULT '',
    submitted_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    checked_at    TEXT,
    UNIQUE (assignment_id, student_id)
);

-- 함께 공부하는 장소(노천탕·역·찻집): 지금 있는 사람, 집중 기록, 남기고 간 글
CREATE TABLE IF NOT EXISTS room_presence (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    place       TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'rest' CHECK (status IN ('focus', 'rest')),
    focus_since TEXT,
    plan_min    INTEGER NOT NULL DEFAULT 25,
    last_seen   TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS focus_logs (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    place       TEXT NOT NULL,
    minutes     INTEGER NOT NULL,
    ended_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_focus_user ON focus_logs(user_id, ended_at);
-- 돌탑: 집중을 한 번 끝내면 돌 하나가 생기고, 학생이 직접 올린다. 장소마다 내 돌탑 하나, 월요일마다 새로 쌓는다.
-- used = 이번 주에 올린 돌 수(무너진 것 포함), height = 지금 단 수(10단까지), falls = 무너진 횟수(화면이 무너지는 모습을 보일 때 견준다)
CREATE TABLE IF NOT EXISTS cairns (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    place       TEXT NOT NULL,
    week        TEXT NOT NULL,
    height      INTEGER NOT NULL DEFAULT 0,
    used        INTEGER NOT NULL DEFAULT 0,
    falls       INTEGER NOT NULL DEFAULT 0,
    fell_at     TEXT,
    PRIMARY KEY (user_id, place)
);
-- 과제 OMR 사진: 학생이 찍어 올린 것. 과제는 조교 시스템 표에 있어 번호가 없으므로 날짜|교재|범위를 열쇠로 쓴다
CREATE TABLE IF NOT EXISTS task_photos (
    id          INTEGER PRIMARY KEY,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    tkey        TEXT NOT NULL,
    day         TEXT NOT NULL DEFAULT '',
    book        TEXT NOT NULL DEFAULT '',
    range       TEXT NOT NULL DEFAULT '',
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    checked_by  INTEGER REFERENCES users(id) ON DELETE SET NULL,
    checked_at  TEXT,
    rejected_at TEXT,
    UNIQUE (student_id, tkey)
);
-- 과제 OMR 사진이 여러 장일 때의 둘째 장부터 (첫 장은 task_photos.file_id)
CREATE TABLE IF NOT EXISTS task_photo_files (
    id          INTEGER PRIMARY KEY,
    photo_id    INTEGER NOT NULL REFERENCES task_photos(id) ON DELETE CASCADE,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    pos         INTEGER NOT NULL DEFAULT 2
);
-- 학생이 접속한 날 (연속 접속 일수용). 하루에 한 줄
CREATE TABLE IF NOT EXISTS visit_days (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    PRIMARY KEY (user_id, day)
);
-- 내 공부 화면에서 직접 재는 공부 시간. 돌고 있는 타이머는 학생마다 하나, 끝내면 timer_logs 에 초 단위로 남긴다.
-- (소도시 명상 집중 기록 focus_logs 와 섞지 않는다: 장소별 순위와 명상 현황에 들어가면 안 된다)
CREATE TABLE IF NOT EXISTS study_timers (
    user_id     INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    started_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS timer_logs (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    seconds     INTEGER NOT NULL,
    ended_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_timer_user ON timer_logs(user_id, ended_at);
-- 플래너: 하루 할 일 한 줄씩 (학생 본인만 본다)
CREATE TABLE IF NOT EXISTS planner_items (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    body        TEXT NOT NULL,
    subject     TEXT NOT NULL DEFAULT '',
    done        INTEGER NOT NULL DEFAULT 0,
    done_at     TEXT,
    position    INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_planner_user_day ON planner_items(user_id, day);
-- 소도시 명상 칠판 채팅 (노천탕 화롯가처럼 자리에 앉은 학생만 쓴다)
CREATE TABLE IF NOT EXISTS room_chat (
    id          INTEGER PRIMARY KEY,
    place       TEXT NOT NULL,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_room_chat_place ON room_chat(place, id);
-- 과제 답 입력(파일 제출 대신): 학생이 고른 답을 서버가 채점
CREATE TABLE IF NOT EXISTS task_answers (
    id            INTEGER PRIMARY KEY,
    assignment_id INTEGER NOT NULL REFERENCES assignments(id) ON DELETE CASCADE,
    student_id    INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    answers       TEXT NOT NULL,
    correct       INTEGER NOT NULL,
    total         INTEGER NOT NULL,
    created_at    TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE (assignment_id, student_id)
);
-- 공지를 실제로 연 학생 (같은 학생은 한 번만)
CREATE TABLE IF NOT EXISTS notice_reads (
    notice_id   INTEGER NOT NULL REFERENCES notices(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    read_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (notice_id, user_id)
);
-- 소도시 명상 '오늘의 운세' (하루에 한 번)
CREATE TABLE IF NOT EXISTS room_fortunes (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    idx         INTEGER NOT NULL,
    tied        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, day)
);
-- 학생끼리 팔로우 (닉네임으로만 보인다)
CREATE TABLE IF NOT EXISTS follows (
    follower_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    followee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (follower_id, followee_id),
    CHECK (follower_id != followee_id)
);
CREATE INDEX IF NOT EXISTS idx_follows_followee ON follows(followee_id);
CREATE INDEX IF NOT EXISTS idx_focus_place ON focus_logs(place, ended_at);
CREATE TABLE IF NOT EXISTS room_notes (
    id          INTEGER PRIMARY KEY,
    place       TEXT NOT NULL,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    body        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE INDEX IF NOT EXISTS idx_room_notes_place ON room_notes(place, created_at);

-- 질문 조회: 한 사람이 하루에 한 번만 센다 (새로고침으로 부풀지 않게)
CREATE TABLE IF NOT EXISTS question_views (
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day         TEXT NOT NULL,
    PRIMARY KEY (question_id, user_id, day)
);
CREATE INDEX IF NOT EXISTS idx_question_views_day ON question_views(day);
-- Q&A 게시판 신고: 학생이 다른 학생의 글을 신고한다. 조교와 선생님이 보고 숨기거나(hidden) 문제 없음(dismissed)으로 닫는다
CREATE TABLE IF NOT EXISTS question_reports (
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    reason      TEXT NOT NULL DEFAULT '',
    state       TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'hidden', 'dismissed')),
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (question_id, student_id)
);
-- Q&A 게시판 차단: 차단한 학생의 글은 내 화면에 나오지 않는다
CREATE TABLE IF NOT EXISTS question_blocks (
    student_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    blocked_id  INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (student_id, blocked_id)
);
-- 소도시 명상의 칠판 글(chat)과 남긴 글(note) 신고. 신고한 학생에게는 바로 안 보이고 강사와 조교가 보고 지운다
CREATE TABLE IF NOT EXISTS room_reports (
    kind        TEXT NOT NULL CHECK (kind IN ('chat', 'note')),
    item_id     INTEGER NOT NULL,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (kind, item_id, user_id)
);
-- Q&A 게시판 스크랩: 다시 보고 싶은 질문을 모아 둔다 (본인만 본다)
CREATE TABLE IF NOT EXISTS question_scraps (
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    PRIMARY KEY (user_id, question_id)
);

-- 웹 푸시 구독 (브라우저마다 하나)
CREATE TABLE IF NOT EXISTS push_subs (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    endpoint    TEXT NOT NULL UNIQUE,
    p256dh      TEXT NOT NULL,
    auth        TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 문항 그림: 회차의 문항마다 한 장 (조교가 올림, tools/split_items.py 로 시험지 PDF 에서 자름). 학생에게는 워터마크를 얹어 보여 준다
CREATE TABLE IF NOT EXISTS mock_item_images (
    mock_id     INTEGER NOT NULL REFERENCES mocks(id) ON DELETE CASCADE,
    item_no     INTEGER NOT NULL,
    file_id     INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE,
    PRIMARY KEY (mock_id, item_no)
);

-- 앱(안드로이드·아이폰) 푸시 토큰: 기기마다 하나 (Firebase 클라우드 메시징, lms/fcm.py)
CREATE TABLE IF NOT EXISTS app_tokens (
    id          INTEGER PRIMARY KEY,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token       TEXT NOT NULL UNIQUE,
    platform    TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);

-- 공지 좋아요 (한 사람 한 번)
CREATE TABLE IF NOT EXISTS notice_likes (
    notice_id   INTEGER NOT NULL REFERENCES notices(id) ON DELETE CASCADE,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    PRIMARY KEY (notice_id, user_id)
);
"""



BUSY_SECONDS = 15     # 다른 쓰기가 끝나기를 기다리는 시간 (기본 5초는 몰릴 때 'database is locked' 가 난다)


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"], timeout=BUSY_SECONDS)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
        g.db.execute("PRAGMA synchronous = NORMAL")      # WAL 에서 권장: 정전에도 DB 는 안 깨지고 마지막 몇 건만 잃을 수 있다
    return g.db


def close_db(_exc=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


# 조교 시스템(구글 시트)에서 받은 학생코드 기준 자료 (sysdata.py)
SYS_SCHEMA = """
CREATE TABLE IF NOT EXISTS sys_rows (
    id      INTEGER PRIMARY KEY,
    tbl     TEXT NOT NULL,
    code    TEXT NOT NULL,
    data    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sys_rows_code ON sys_rows (code, tbl);
CREATE TABLE IF NOT EXISTS sys_sync (
    tbl       TEXT PRIMARY KEY,
    n_rows    INTEGER NOT NULL,
    synced_at TEXT NOT NULL,
    source    TEXT NOT NULL
);
-- 학생이 웹에서 고른 '다시 풀기' 결과 (시트가 가져간다)
CREATE TABLE IF NOT EXISTS sys_redo (
    code      TEXT NOT NULL,
    exam      TEXT NOT NULL,
    item_no   INTEGER NOT NULL,
    result    TEXT NOT NULL,
    at        TEXT NOT NULL,
    PRIMARY KEY (code, exam, item_no)
);
"""


def init_db(path):
    from nickname import generate_nickname, is_banned

    conn = sqlite3.connect(path, timeout=BUSY_SECONDS)
    # WAL: 쓰는 동안에도 읽기가 막히지 않는다. DB 파일에 남는 설정이라 한 번만 켜면 된다.
    # 옆에 -wal, -shm 파일이 생긴다: 백업하거나 옮길 때는 세 파일을 함께, 또는 서버를 멈춘 뒤에.
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    conn.executescript(SYS_SCHEMA)
    # 단과/재종 구분: 반에 붙인다 (학생은 가입한 반을 따른다)
    _add_column(conn, "classes", "track", "TEXT NOT NULL DEFAULT '재종'")
    # 퀴즈·게임 실제 푼 시간: 답할 때마다 직전 답에서 지난 시간(최대 3분)을 더한다
    _add_column(conn, "game_rounds", "last_at", "TEXT")
    _add_column(conn, "books", "kind", "TEXT NOT NULL DEFAULT '모의고사'")   # 모의고사 / 복습 테스트
    _add_column(conn, "game_rounds", "active_sec", "INTEGER NOT NULL DEFAULT 0")
    # 기존 DB 이전: 새로 생긴 열 추가
    _add_column(conn, "task_photos", "rejected_at", "TEXT")       # 사진을 읽을 수 없어 다시 제출을 요청한 때
    _add_column(conn, "users", "nickname", "TEXT")
    _add_column(conn, "users", "display_name", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "users", "disabled", "INTEGER NOT NULL DEFAULT 0")
    _allow_assistant_role(conn)
    _release_file_owner(conn)
    _add_column(conn, "questions", "qtype", "TEXT NOT NULL DEFAULT '학습질문'")
    _add_column(conn, "notices", "tag", "TEXT NOT NULL DEFAULT '공지'")
    _add_column(conn, "notices", "textbook", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "classes", "join_code", "TEXT")
    _add_column(conn, "classes", "join_open", "INTEGER NOT NULL DEFAULT 1")
    # Google 계정 연결, 한 기기 로그인(학생), 공지 고정·조회수
    _add_column(conn, "users", "google_sub", "TEXT")
    _add_column(conn, "signup_requests", "google_sub", "TEXT")
    # 과제: 정답(JSON 목록)·단원(JSON 목록)·정답·해설 PDF·문항별 해설(JSON)
    _add_column(conn, "assignments", "answer_key", "TEXT NOT NULL DEFAULT '[]'")
    _add_column(conn, "assignments", "units", "TEXT NOT NULL DEFAULT '[]'")
    _add_column(conn, "assignments", "solution_file_id", "INTEGER")
    _add_column(conn, "assignments", "solutions", "TEXT NOT NULL DEFAULT '{}'")
    if _add_column(conn, "notices", "renotified_at", "TEXT"):
        # 기능이 생기기 전 공지는 읽음 기록이 없으니 다시 알리지 않는다
        conn.execute("UPDATE notices SET renotified_at = created_at")
    _add_column(conn, "signup_requests", "google_email", "TEXT")
    _add_column(conn, "users", "google_email", "TEXT")
    _add_column(conn, "users", "session_version", "INTEGER NOT NULL DEFAULT 0")
    # 채점 알림을 보냈는가. 이 칸을 넣기 전의 기록은 보낸 것으로 친다(기본값 1). 새로 들어오는 기록은 0 으로 넣는다(exams.sync_entries)
    _add_column(conn, "mock_entries", "notified", "INTEGER NOT NULL DEFAULT 1")
    _add_column(conn, "users", "device_sv", "TEXT")       # 기기 종류별 로그인 버전 {"phone": 2, "tablet": 1} (security.end_device)
    # 교재 이름이 바뀌었다 (2026-11-29): 개념서 LINE UP -> FRAMING, 기출문제집 FRAMING -> Release Point.
    # 옛 '라인업'이 남아 있을 때만 한 번 옮긴다 (기출을 먼저 옮겨야 이름이 겹치지 않는다).
    if conn.execute("SELECT 1 FROM handouts WHERE kind = '라인업' LIMIT 1").fetchone():
        conn.execute("UPDATE OR IGNORE handouts SET kind = '릴리즈포인트', title = REPLACE(title, 'FRAMING', 'Release Point') WHERE kind = '프레이밍'")
        conn.execute("UPDATE OR IGNORE handouts SET kind = '프레이밍', title = REPLACE(title, 'LINE UP', 'FRAMING') WHERE kind = '라인업'")
    for old, new in (("buy_lineup", "buy_concept"), ("buy_framing", "buy_release")):      # 구매 링크 열쇠
        conn.execute("UPDATE OR IGNORE settings SET key = ? WHERE key = ?", (new, old))
        conn.execute("DELETE FROM settings WHERE key = ?", (old,))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_google_sub ON users(google_sub)")
    _add_column(conn, "notices", "pinned", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "notices", "views", "INTEGER NOT NULL DEFAULT 0")
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_classes_join_code ON classes(join_code)")
    # 자주 묻는 질문(FAQ)으로 고정
    _add_column(conn, "questions", "faq", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "questions", "unit", "TEXT NOT NULL DEFAULT ''")   # 학습질문 대단원 (조교가 단원별로 거른다)
    _add_column(conn, "game_rounds", "picks", "TEXT")   # 객관식: 문제마다 바로 채점한 답 (한 번 고르면 고정)
    _add_column(conn, "timetable", "room", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "timetable", "period", "TEXT NOT NULL DEFAULT ''")      # 교시 (2교시, 1기 …)
    _add_column(conn, "timetable", "hall", "TEXT NOT NULL DEFAULT ''")        # 관 (M3관, 목동관 …)
    _add_column(conn, "classes", "group_id", "INTEGER REFERENCES course_groups(id) ON DELETE SET NULL")   # 진도 그룹
    # 3D 소도시 명상: 위치·자세·캐릭터 색
    _add_column(conn, "room_presence", "px", "REAL NOT NULL DEFAULT 0")
    _add_column(conn, "room_presence", "pz", "REAL NOT NULL DEFAULT 0")
    _add_column(conn, "room_presence", "ry", "REAL NOT NULL DEFAULT 0")
    _add_column(conn, "room_presence", "pose", "TEXT NOT NULL DEFAULT 'stand'")
    _add_column(conn, "room_presence", "seat", "INTEGER")
    # 친구들에게도 보이는 동작(물 튕기기·커피 마시기 등): 이름과 번호(누를 때마다 1씩 늘어남)
    _add_column(conn, "room_presence", "act", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "room_presence", "act_seq", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "users", "avatar_color", "TEXT")
    _add_column(conn, "room_chat", "board", "INTEGER NOT NULL DEFAULT 0")
    _add_column(conn, "mocks", "review", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "mocks", "review_by", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "mocks", "review_at", "TEXT")
    _add_column(conn, "mocks", "items", "TEXT NOT NULL DEFAULT '[]'")          # 문항정보 (단원·핵심개념·선지구성·보기함정 …)
    _add_column(conn, "mocks", "exam_date", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "students", "parent_phone_enc", "TEXT")                 # 학부모 연락처 (암호화). 수험번호 = 뒤 8자리
    _add_column(conn, "students", "sms_ok", "INTEGER NOT NULL DEFAULT 1")     # 학부모 문자 수신 동의
    _add_column(conn, "classes", "is_test", "INTEGER NOT NULL DEFAULT 0")     # 연습반 (실장 TEST반): 실제 회차·통계와 섞지 않는다
    _add_column(conn, "books", "is_practice", "INTEGER NOT NULL DEFAULT 0")   # 연습 회차 (연습반 학생만)
    # 시험 평가 (강사·조교 동등): 난이도 1~5, 시간 여유, 킬러 문항, 해설 영상 + 기존 총평(review)
    _add_column(conn, "mocks", "eval_level", "INTEGER")
    _add_column(conn, "mocks", "eval_time", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "mocks", "eval_killer", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "mocks", "eval_video", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "exam_results", "ta_note", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "exam_absent", "kind", "TEXT NOT NULL DEFAULT 'absent'")
    _add_column(conn, "questions", "hidden", "INTEGER NOT NULL DEFAULT 0")     # 신고를 받아 조교가 숨긴 글 (쓴 학생과 조교에게만 보인다)
    # 학습상담: 학생이 조교를 지정(없으면 누구나), 답변 뒤 학생이 1~5점 평가. 조교 소개 한 줄
    _add_column(conn, "questions", "assignee_id", "INTEGER REFERENCES users(id) ON DELETE SET NULL")
    _add_column(conn, "questions", "rating", "INTEGER")
    _add_column(conn, "users", "ta_intro", "TEXT NOT NULL DEFAULT ''")
    _add_column(conn, "users", "delete_at", "TEXT")                           # 학생이 계정 삭제를 누른 뒤 실제로 지울 시각 (7일 유예, security.purge_deleted)
    _add_column(conn, "users", "totp_enc", "TEXT")                            # 2단계 인증의 비밀 값(암호화). 있으면 로그인 때 6자리 번호를 묻는다
    _add_column(conn, "users", "totp_last", "INTEGER NOT NULL DEFAULT 0")     # 마지막으로 받은 번호의 시간 칸 (같은 번호를 다시 받지 않는다)
    _add_column(conn, "users", "need_diag", "INTEGER NOT NULL DEFAULT 0")      # 2 = 기본 설문부터(basic.py), 1 = 시험지 유형 진단만 남음(diag.py), 0 = 끝. 새 학생 계정만 2 로 만든다
    _add_column(conn, "students", "parent_token", "TEXT")                     # 학부모 리포트 비밀 링크  # 조교가 직접 쓴 피드백 (학부모 문자에 들어감)
    _add_column(conn, "exam_results", "ta_by", "INTEGER")
    _add_column(conn, "exam_results", "ta_at", "TEXT")
    # 복습 테스트·모의고사 1~50회를 미리 만들어 둔다 (문항 수 0 = 아직 결과 없음, 엑셀을 올리면 정해진다)
    if conn.execute("SELECT 1 FROM settings WHERE key = 'seed_exam_rounds'").fetchone() is None:
        for kind in ("복습 테스트", "모의고사"):
            cur = conn.execute("INSERT INTO books (title, subject, expires_on, kind) VALUES (?, '통합과학', '2099-12-31', ?)",
                               (kind, kind))
            for n in range(1, 51):
                conn.execute("""INSERT INTO mocks (book_id, round_no, n_items, full_score, answer_key, points)
                                VALUES (?, ?, 0, 0, '[]', '[]')""", (cur.lastrowid, n))
        conn.execute("INSERT INTO settings (key, value) VALUES ('seed_exam_rounds', '1')")
    # 대구 MDS 반은 단과 (한 번만 바꾼다: 이후 선생님이 바꾼 값은 그대로 둔다)
    # 오답 노트 이유 '조건 놓침' → 분석·첨삭과 같은 '조건 독해' (한 번만)
    if conn.execute("SELECT 1 FROM settings WHERE key = 'mig_reason_cond'").fetchone() is None:
        conn.execute("UPDATE wrong_notes SET reason = '조건 독해' WHERE reason = '조건 놓침'")
        conn.execute("INSERT INTO settings (key, value) VALUES ('mig_reason_cond', '1')")
    # 틀린 이유를 여러 개 고르게 되면서 (2026-11-29): 예전에 하나씩 고른 이유를 새 칸(reasons)으로 옮긴다 (한 번만)
    _add_column(conn, "wrong_notes", "reasons", "TEXT NOT NULL DEFAULT ''")
    # 맞힌 문항의 세부: {"unsure": {"7": ["approach", "g"]}, "guess": {...}} (exams.PARTS)
    _add_column(conn, "wrong_checks", "detail", "TEXT NOT NULL DEFAULT ''")
    if conn.execute("SELECT 1 FROM settings WHERE key = 'mig_reasons_multi'").fetchone() is None:
        for old, new in (("개념 부족", "concept"), ("자료 해석", "data"), ("조건 독해", "cond"), ("계산 실수", "calc"), ("시간 부족", "time"), ("찍음", "time")):
            conn.execute("UPDATE wrong_notes SET reasons = ? WHERE reason = ? AND reasons = ''", (new, old))
        conn.execute("INSERT INTO settings (key, value) VALUES ('mig_reasons_multi', '1')")
    conn.execute("UPDATE wrong_notes SET reason = '시간 부족' WHERE reason = '찍음'")   # '찍음'은 이제 '시간이 부족해서 찍었어요' 하나다
    if conn.execute("SELECT 1 FROM settings WHERE key = 'mig_mds_dangwa'").fetchone() is None:
        conn.execute("UPDATE classes SET track = '단과' WHERE name LIKE '%MDS%'")
        conn.execute("INSERT INTO settings (key, value) VALUES ('mig_mds_dangwa', '1')")
    code_taken = lambda c: conn.execute("SELECT 1 FROM classes WHERE join_code = ?", (c,)).fetchone() is not None
    for (cid,) in conn.execute("SELECT id FROM classes WHERE join_code IS NULL").fetchall():
        conn.execute("UPDATE classes SET join_code = ? WHERE id = ?", (new_join_code(code_taken), cid))
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_nickname ON users(nickname)")
    taken = lambda nick: conn.execute("SELECT 1 FROM users WHERE nickname = ?", (nick,)).fetchone() is not None
    # 닉네임이 없거나, 이제 쓰지 않는 말이 든 닉네임은 다시 뽑는다 (nickname.is_banned)
    for uid, nick in conn.execute("SELECT id, nickname FROM users WHERE role = 'student'").fetchall():
        if nick is None or is_banned(nick):
            conn.execute("UPDATE users SET nickname = ? WHERE id = ?", (generate_nickname(taken), uid))
    conn.commit()
    conn.close()


def _rebuild_table(conn, table, columns):
    """SQLite 는 CHECK·외래키를 바꿀 수 없으므로 표를 새로 만들어 데이터를 옮긴다."""
    conn.commit()
    conn.execute("PRAGMA foreign_keys = OFF")
    col_list = ", ".join(row[1] for row in conn.execute(f"PRAGMA table_info({table})"))
    conn.executescript(f"""
        BEGIN;
        CREATE TABLE {table}_new ({columns});
        INSERT INTO {table}_new ({col_list}) SELECT {col_list} FROM {table};
        DROP TABLE {table};
        ALTER TABLE {table}_new RENAME TO {table};
        COMMIT;
    """)
    conn.execute("PRAGMA foreign_keys = ON")


def _table_sql(conn, table):
    return conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)).fetchone()[0]


def _allow_assistant_role(conn):
    """예전 DB 는 users.role 에 'assistant' 가 없다."""
    if "'assistant'" not in _table_sql(conn, "users"):
        _rebuild_table(conn, "users", USERS_COLUMNS)


def _release_file_owner(conn):
    """예전 DB 는 파일을 올린 학생의 계정을 지우려 하면 외래키 오류가 났다."""
    if "ON DELETE SET NULL" not in _table_sql(conn, "files"):
        _rebuild_table(conn, "files", FILES_COLUMNS)


def _add_column(conn, table, column, ddl):
    """없을 때만 칸을 더한다. 새로 더했으면 True."""
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")
        return True
    return False


# 헷갈리는 글자(0/O, 1/I/L)를 뺀 대문자·숫자 8자리 → 약 1조 가지
_JOIN_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def new_join_code(is_taken):
    import secrets
    while True:
        code = "".join(secrets.choice(_JOIN_ALPHABET) for _ in range(8))
        if not is_taken(code):
            return code


TRACKS = ("단과", "재종")


def normalize_card(raw):
    """RFID 카드 일련번호: 공백·하이픈·콜론을 빼고 대문자로. 숫자나 16진수 4~20자만 받는다 (아니면 빈 문자열)."""
    s = "".join(ch for ch in (raw or "").upper() if ch.isalnum())
    return s if 4 <= len(s) <= 20 and all(ch in "0123456789ABCDEF" for ch in s) else ""


def normalize_student_code(raw):
    """가입 코드 비교용: 공백·하이픈을 빼고 대문자로."""
    return "".join(ch for ch in (raw or "").upper() if ch.isalnum())


STUDENT_CODE_PREFIX = "27"     # 학생코드 = 학년도 두 자리 + 숫자 4자리 (예: 271234)


def new_student_code():
    """사이트에서 만드는 학생 코드: '27' + 무작위 숫자 4자리 (6자리)."""
    import secrets
    for _ in range(20000):
        code = STUDENT_CODE_PREFIX + "".join(secrets.choice("0123456789") for _ in range(4))
        if query("SELECT 1 FROM student_codes WHERE code = ?", (code,), one=True) is None:
            return code
    raise ValueError("올해 학생코드(27XXXX)를 모두 썼어요.")


def join_code_taken(code):
    return query("SELECT 1 FROM classes WHERE join_code = ?", (code,), one=True) is not None


def nickname_taken(nick):
    return query("SELECT 1 FROM users WHERE nickname = ?", (nick,), one=True) is not None


def query(sql, args=(), one=False):
    cur = get_db().execute(sql, args)
    rows = cur.fetchall()
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    db = get_db()
    cur = db.execute(sql, args)
    db.commit()
    return cur.lastrowid


def get_setting(key, default=""):
    row = query("SELECT value FROM settings WHERE key = ?", (key,), one=True)
    return row["value"] if row else default


def set_setting(key, value):
    execute("INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value))
