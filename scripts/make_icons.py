# 홈 화면 아이콘(PNG) 만들기:  python scripts/make_icons.py  →  icons/icon-180.png, icon-192.png, icon-512.png
# 페이지 강조색(파랑) 바탕 위에 흰 반도체 칩 윤곽과 그 안의 위쪽 화살표(새로 오르는 기업).
# Pillow가 필요합니다(가상환경에는 없으니 시스템 python으로 실행).
from pathlib import Path
from PIL import Image, ImageDraw

out = Path(__file__).resolve().parent.parent / 'icons'
out.mkdir(exist_ok=True)

S = 1024
img = Image.new('RGB', (S, S), (0x2f, 0x5b, 0xd3))
d = ImageDraw.Draw(img)
W = round(S * .045)

# 칩 몸통
a, b = S * .27, S * .73
d.rounded_rectangle([a, a, b, b], radius=S * .06, outline='white', width=W)
# 핀: 네 변에 3개씩
for t in (.38, .50, .62):
    p = S * t
    for (x0, y0, x1, y1) in [(p, S * .15, p, a), (p, b, p, S * .85), (S * .15, p, a, p), (b, p, S * .85, p)]:
        d.line([(x0, y0), (x1, y1)], fill='white', width=round(S * .035))
# 위쪽 화살표
cx = S * .5
d.polygon([(cx, S * .35), (S * .62, S * .50), (S * .38, S * .50)], fill='white')
d.rectangle([cx - S * .04, S * .49, cx + S * .04, S * .64], fill='white')

for size in (180, 192, 512):
    img.resize((size, size), Image.LANCZOS).save(out / f'icon-{size}.png', optimize=True)
    print('saved', size)
