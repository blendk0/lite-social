"""아이콘: 짙은 모서리 둥근 사각 + 비스듬히 겹친 게시물 두 장(뒤 LITE 노랑 · 앞 흰색) → web/img/icon.png · icon.ico
평면 도형만 (그라데이션 · 빛 효과 없음). 1024 로 그려 줄여서 가장자리가 매끄럽다."""
import os
from PIL import Image, ImageDraw

out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web', 'img')
os.makedirs(out, exist_ok=True)
S, BG, FG, ACC = 1024, (20, 20, 20, 255), (240, 240, 242, 255), (255, 212, 0, 255)
im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle([32, 32, S - 32, S - 32], radius=210, fill=BG)
d.rounded_rectangle([392, 222, 792, 642], radius=70, fill=ACC)                 # 뒤 게시물
d.rounded_rectangle([212, 362, 652, 822], radius=74, fill=BG)                  # 앞 게시물 테두리(바탕색 틈)
d.rounded_rectangle([232, 382, 632, 802], radius=64, fill=FG)                  # 앞 게시물
d.rounded_rectangle([282, 682, 582, 732], radius=25, fill=BG)                  # 글 한 줄
d.ellipse([282, 432, 402, 552], fill=BG)                                       # 프로필 점
im.resize((512, 512), Image.LANCZOS).save(os.path.join(out, 'icon.png'))
im.save(os.path.join(out, 'icon.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print('ok')
