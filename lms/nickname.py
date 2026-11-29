"""학생 닉네임 자동 생성: '관형어 + 동물' (예: 달리는 하마). 공개 Q&A 게시판에서 실명 대신 사용."""
import secrets

MODIFIERS = [
    "달리는", "뛰는", "헤엄치는", "날아가는", "춤추는", "웃는", "졸린", "배고픈", "용감한",
    "똑똑한", "부지런한", "느긋한", "씩씩한", "수줍은", "신난", "조용한", "반짝이는", "꿈꾸는", "공부하는",
    "생각하는", "집중하는", "책읽는", "구르는", "점프하는", "산책하는", "기지개켜는", "하품하는", "궁금한", "차분한",
    "명랑한", "든든한", "재빠른", "꼼꼼한", "다정한", "당당한", "성실한", "튼튼한", "포근한", "열정적인",
    "미소짓는", "손흔드는", "휘파람부는", "낮잠자는", "도전하는", "빛나는", "힘찬", "슬기로운", "날렵한", "엉뚱한",
]

# 특정 인물을 조롱하는 말로 읽힐 수 있는 것은 쓰지 않는다 (운영자 지시 2026-11-29): '노'로 시작하는 관형어, 코알라, 부엉이
ANIMALS = [
    "하마", "사슴", "호랑이", "사자", "토끼", "고양이", "강아지", "판다", "펭귄", "여우",
    "곰", "다람쥐", "돌고래", "고래", "수달", "거북이", "기린", "코끼리", "얼룩말",
    "치타", "늑대", "너구리", "고슴도치", "햄스터", "알파카", "라마", "캥거루", "미어캣", "비버",
    "독수리", "참새", "앵무새", "두루미", "오리", "백조", "물개", "바다표범", "해달", "북극곰",
    "표범", "재규어", "족제비", "청설모", "두더지", "양", "염소", "망아지", "나무늘보", "카피바라",
]
BANNED_ANIMALS = ("코알라", "부엉이")


def is_banned(nick):
    """예전에 배정된 닉네임 가운데 다시 뽑아야 하는 것."""
    words = (nick or "").split()
    return bool(words) and (words[0].startswith("노") or any(a in words for a in BANNED_ANIMALS))


assert not any(is_banned(f"{m} {a}") for m in MODIFIERS for a in ANIMALS)


def generate_nickname(is_taken):
    """is_taken(nick) -> bool. 조합이 겹치면 다시 뽑고, 거의 다 찼으면 숫자를 붙인다."""
    for _ in range(200):
        nick = f"{secrets.choice(MODIFIERS)} {secrets.choice(ANIMALS)}"
        if not is_taken(nick):
            return nick
    while True:
        nick = f"{secrets.choice(MODIFIERS)} {secrets.choice(ANIMALS)} {secrets.randbelow(900) + 100}"
        if not is_taken(nick):
            return nick
