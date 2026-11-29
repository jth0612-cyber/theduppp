# 표지 PDF(뒤표지 | 책등 | 앞표지 한 장)에서 앞표지를 잘라, 바닥에 비스듬히 겹쳐 놓인 책 사진처럼 그린다.
# python mock.py framing | release
import sys, math, numpy as np, cv2
from PIL import Image

SS = 2; W, H = 1230 * SS, 820 * SS
BW, BH = 210.0, 297.0                                  # 판형 (mm)

def front(i):
    im = cv2.imread("c%d_p1.png" % i)                  # BGR
    h, w = im.shape[:2]; fw = int(round(h * BW / BH))
    spine_w = max(4, w - 2 * fw)
    return im[:, w - fw:], im[:, w - fw - spine_w:w - fw], spine_w / h * BH

# ---- 카메라: 앞쪽 위에서 내려다본다 ----
CAM = np.array([0.0, -1500.0, 1350.0]); LOOK = np.array([0.0, -8.0, 0.0]); F = 6.5
fwd = LOOK - CAM; fwd /= np.linalg.norm(fwd)
right = np.cross(fwd, [0, 0, 1.0]); right /= np.linalg.norm(right)
up = np.cross(right, fwd)
def proj(p):
    d = np.asarray(p, float) - CAM
    x, y, z = d @ right, d @ up, d @ fwd
    return [W / 2 + F * W / 2 * x / z, H / 2 - F * W / 2 * y / z]

def corners(cx, cy, ang, z):
    """위에서 볼 때 시계 방향으로 ang 도 돌린 책의 네 귀 (왼위, 오른위, 오른아래, 왼아래: 표지 그림의 귀 순서)"""
    a = math.radians(-ang); c, s = math.cos(a), math.sin(a)
    out = []
    for lx, ly in [(-BW / 2, BH / 2), (BW / 2, BH / 2), (BW / 2, -BH / 2), (-BW / 2, -BH / 2)]:
        out.append((cx + lx * c - ly * s, cy + lx * s + ly * c, z))
    return out

def poly(pts): return np.array([proj(p) for p in pts], np.float32)

def background():
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    g = 0.5 * (y / H) + 0.25 * (1 - x / W)
    d = np.hypot((x - W * 0.42) / W, (y - H * 0.45) / H)
    v = 226 - 16 * g - 26 * d ** 1.6
    return np.dstack([v + 3, v + 1.5, v]).clip(0, 255)   # BGR, 아주 조금 푸른 회색

def shade(img, pts, strength, blur, dx=10 * SS, dy=14 * SS):
    m = np.zeros((H, W), np.float32)
    cv2.fillConvexPoly(m, (pts + [dx, dy]).astype(np.int32), 1.0, cv2.LINE_AA)
    m = cv2.GaussianBlur(m, (0, 0), blur * SS)
    return img * (1 - strength * m[..., None])

def draw(img, book, cx, cy, ang, z0):
    cover, spine, t = book
    base, top = corners(cx, cy, ang, z0), corners(cx, cy, ang, z0 + t)
    img = shade(img, poly(base), 0.34, 16)                           # 넓고 옅은 그림자
    img = shade(img, poly(base), 0.30, 4, 3 * SS, 4 * SS)            # 닿는 자리의 진한 그림자
    # 옆면: 카메라 쪽을 보는 면만. 0-1 책머리, 1-2 책배, 2-3 책발, 3-0 책등
    cen = np.array([cx, cy, z0])
    for i in range(4):
        j = (i + 1) % 4
        mid = (np.array(base[i]) + np.array(base[j])) / 2
        if (mid - cen)[:2] @ (CAM - mid)[:2] <= 0: continue
        quad = poly([top[i], top[j], base[j], base[i]])
        if i == 3:                                                   # 책등: 표지에서 잘라 둔 띠
            hh, ww = spine.shape[:2]
            src = np.array([[ww, hh], [ww, 0], [0, 0], [0, hh]], np.float32)   # top[3]=왼아래 귀
            M = cv2.getPerspectiveTransform(src, quad)
            face = cv2.warpPerspective(spine, M, (W, H), flags=cv2.INTER_AREA).astype(np.float32) * 0.9
        else:                                                        # 종이 단면
            face = np.zeros((H, W, 3), np.float32); face[:] = (214, 226, 232)
            face *= 0.9 if i == 2 else 0.8
        m = np.zeros((H, W), np.float32); cv2.fillConvexPoly(m, quad.astype(np.int32), 1.0, cv2.LINE_AA)
        img = img * (1 - m[..., None]) + face * m[..., None]
    hh, ww = cover.shape[:2]
    src = np.array([[0, 0], [ww, 0], [ww, hh], [0, hh]], np.float32); dst = poly(top)
    M = cv2.getPerspectiveTransform(src, dst)
    small = cv2.resize(cover, None, fx=0.75, fy=0.75, interpolation=cv2.INTER_AREA)
    M2 = M @ np.diag([1 / 0.75, 1 / 0.75, 1.0])
    face = cv2.warpPerspective(small, M2, (W, H), flags=cv2.INTER_LINEAR).astype(np.float32)
    m = np.zeros((H, W), np.float32); cv2.fillConvexPoly(m, dst.astype(np.int32), 1.0, cv2.LINE_AA)
    lit = np.linspace(1.0, 0.955, H, dtype=np.float32)[:, None, None]   # 앞쪽이 아주 조금 어둡다
    img = img * (1 - m[..., None]) + face * lit * m[..., None]
    cv2.polylines(img, [dst.astype(np.int32)], True, (150, 150, 150), 1, cv2.LINE_AA)
    return img

def fan(books, a0, steps, pivot=(-150.0, -120.0), cx0=-55.0, cy0=-5.0, slide=(10.0, 4.0)):
    """books: 맨 위(앞) 책부터. steps: 앞 책에서 다음 책으로 갈 때 더 트는 각도. 뒤 책부터 그린다."""
    angs = [a0]
    for s in steps: angs.append(angs[-1] + s)
    place = []
    for k, (b, a) in enumerate(zip(books, angs)):
        d = math.radians(-(a - a0)); c, s = math.cos(d), math.sin(d)
        vx, vy = cx0 - pivot[0], cy0 - pivot[1]
        place.append((b, pivot[0] + vx * c - vy * s + slide[0] * k, pivot[1] + vx * s + vy * c + slide[1] * k, a))
    img = background(); z = 0.0
    for b, x, y, a in reversed(place):
        img = draw(img, b, x, y, a, z); z += b[2] * 0.55            # 겹친 만큼만 조금씩 올라간다
    return img

which = sys.argv[1]
def lay_out(lay):
    img = background(); z = 0.0
    for b_, x, y, a_ in reversed(lay):                               # 뒤 책부터 그린다
        img = draw(img, b_, x, y, a_, z); z += b_[2] * 0.55
    return img

if which == "framing":   # I 을 앞에, II 를 뒤 오른쪽으로 떼어서 (LOGIC BUILD 사진과 같은 놓임)
    img = lay_out([(front(0), -78.0, -52.0, 21.0), (front(1), 84.0, 62.0, 31.0)])
else:   # 문제편 두 권은 앞쪽에 살짝 벌려서, 해설편 두 권은 뒤 오른쪽으로 멀리 떼어 살짝 벌려서 (LOGIC BUILD 사진과 같은 놓임)
    F *= 1.0
    lay = [(front(2), -92.0, -62.0, 20.0), (front(3), -58.0, -36.0, 33.0),          # 맨 위부터
           (front(4), 78.0, 62.0, 30.0), (front(5), 114.0, 82.0, 43.0)]
    img = lay_out(lay)
out = cv2.resize(img.clip(0, 255).astype(np.uint8), (W // SS, H // SS), interpolation=cv2.INTER_AREA)
Image.fromarray(out[..., ::-1]).save(which + ".png")
print("ok", which)
