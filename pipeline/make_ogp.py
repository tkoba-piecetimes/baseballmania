# -*- coding: utf-8 -*-
"""OGP画像（1200x630）を生成して assets/ogp.png に保存する。一度実行してコミットすればよい。
背景は assets/hero.jpg を暗くしてぼかしたもの。要 Pillow と日本語フォント（Windows: 游ゴシック）。"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "ogp.png"
HERO = ROOT / "assets" / "hero.jpg"

INK = (7, 26, 51)         # generate_site.py の --navy
ACCENT = (209, 163, 38)   # generate_site.py の --accent
WHITE = (255, 255, 255)
GRAY = (203, 214, 230)

FONT_CANDIDATES = [
    "C:/Windows/Fonts/YuGothB.ttc",
    "C:/Windows/Fonts/meiryob.ttc",
    "C:/Windows/Fonts/NotoSansJP-VF.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
]
FONT = next(f for f in FONT_CANDIDATES if Path(f).exists())

W, H = 1200, 630

# 背景: ヒーロー画像を暗くしてぼかし、左側を濃い紺で覆って文字を読みやすくする
img = Image.open(HERO).convert("RGB")
scale = max(W / img.width, H / img.height)
img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
left, top = (img.width - W) // 2, (img.height - H) // 2
img = img.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(6))
img = Image.blend(img, Image.new("RGB", (W, H), INK), 0.62)
shade = Image.new("L", (W, H))
sd = ImageDraw.Draw(shade)
for x in range(W):
    sd.line([(x, 0), (x, H)], fill=max(0, int(235 * (1 - x / (W * 0.85)))))
img = Image.composite(Image.new("RGB", (W, H), INK), img, shade)
d = ImageDraw.Draw(img)

title = ImageFont.truetype(FONT, 108)
sub = ImageFont.truetype(FONT, 42)
small = ImageFont.truetype(FONT, 28)

d.rectangle([70, 200, 96, 308], fill=ACCENT)
d.text((130, 190), "ベースボールマニア", font=title, fill=WHITE)
d.text((132, 345), "大学野球の試合結果・日程・順位を毎日更新", font=sub, fill=GRAY)
d.text((132, 420), "各連盟の試合結果・順位表・チーム戦績データ", font=small, fill=GRAY)

d.rectangle([0, H - 14, W, H], fill=ACCENT)
d.text((132, H - 92), "JAPAN  COLLEGE  BASEBALL", font=small, fill=ACCENT)

OUT.parent.mkdir(parents=True, exist_ok=True)
# 写真を含むため、色数を減らして300KB以下に収める
img.quantize(colors=200, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(OUT, "PNG", optimize=True)
print(f"OK: {OUT} ({OUT.stat().st_size // 1024} KB)")
