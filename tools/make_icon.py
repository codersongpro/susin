"""신통픽 앱 아이콘(픽 표시)을 그린다.

    python3 tools/make_icon.py

남보라(소통픽) 원과 청록(수신픽) 원이 겹치고, 그 위에 흰 체크가 지나간다.
두 도구가 한 앱이고, 받는 사람을 골라 담는다는 뜻이다. 색은 theme.py 와 같은 계열이다.
크게 그린 뒤 줄여서 16px 에서도 뭉개지지 않게 한다.

결과
  assets/icon.ico  exe 와 창 아이콘 (16~256px 여러 크기)
  assets/icon.png  256px (앱 창 아이콘, 랜딩페이지 파비콘, 소개 영상)
"""

import os
import sys

from PIL import Image, ImageChops, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = 1024                       # 그리는 크기
PURPLE = (108, 117, 242)       # 소통픽 primary 를 밝힌 색
TEAL = (38, 196, 170)          # 수신픽 tertiary 를 밝힌 색
BG_TOP, BG_BOTTOM = (34, 38, 98), (12, 14, 40)


def _mask(draw_fn):
    m = Image.new('L', (S, S), 0)
    draw_fn(ImageDraw.Draw(m))
    return m


def draw(size=S):
    # 바탕: 둥근 사각형, 위가 조금 밝은 남색
    grad = Image.new('RGB', (1, S))
    for y in range(S):
        p = y / (S - 1)
        grad.putpixel((0, y), tuple(round(a + (b - a) * p) for a, b in zip(BG_TOP, BG_BOTTOM)))
    img = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    bg = grad.resize((S, S))
    img.paste(bg, (0, 0), _mask(lambda d: d.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=255)))

    # 두 원: 청록(왼쪽, 수신픽) 과 남보라(오른쪽, 소통픽). 겹친 곳은 두 색을 섞어 밝게
    r = 268
    left = _mask(lambda d: d.ellipse((392 - r, 512 - r, 392 + r, 512 + r), fill=255))
    right = _mask(lambda d: d.ellipse((632 - r, 512 - r, 632 + r, 512 + r), fill=255))
    both = ImageChops.multiply(left, right)
    img.paste(TEAL, (0, 0), left)
    img.paste(PURPLE, (0, 0), right)
    mix = tuple(min(255, round((a + b) / 2 * 1.32)) for a, b in zip(TEAL, PURPLE))
    img.paste(mix, (0, 0), both)

    # 흰 체크: 굵게, 끝은 둥글게
    w = 92
    pts = [(338, 520), (468, 650), (712, 380)]
    check = _mask(lambda d: (d.line(pts, fill=255, width=w, joint='curve'),
                             [d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=255) for x, y in pts]))
    img.paste((255, 255, 255), (0, 0), check)
    return img if size == S else img.resize((size, size), Image.LANCZOS)


def main():
    out = os.path.join(ROOT, 'assets')
    big = draw()
    big.resize((256, 256), Image.LANCZOS).save(os.path.join(out, 'icon.png'), optimize=True)
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    big.save(os.path.join(out, 'icon.ico'), sizes=[(n, n) for n in sizes])
    sys.stdout.reconfigure(encoding='utf-8')
    print('assets/icon.ico, assets/icon.png 를 만들었습니다')


if __name__ == '__main__':
    main()
