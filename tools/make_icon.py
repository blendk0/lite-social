"""아이콘: 검은 바탕에 장부 두 줄(흰 줄 = 팔로워, 노란 줄 = 나만 팔로우). web/img/icon.png · icon.ico"""
import os
from PIL import Image, ImageDraw

out = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'web', 'img')
os.makedirs(out, exist_ok=True)
S = 512
im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)
d.rounded_rectangle((0, 0, S - 1, S - 1), radius=96, fill=(20, 20, 20, 255))
d.rounded_rectangle((104, 150, 408, 214), radius=12, fill=(238, 239, 241, 255))
d.rounded_rectangle((104, 248, 330, 312), radius=12, fill=(238, 239, 241, 255))
d.rounded_rectangle((330, 248, 408, 312), radius=12, fill=(255, 212, 0, 255))
d.rectangle((104, 350, 408, 360), fill=(238, 239, 241, 255))
d.rectangle((104, 374, 408, 384), fill=(238, 239, 241, 255))
im.resize((256, 256), Image.LANCZOS).save(os.path.join(out, 'icon.png'))
im.save(os.path.join(out, 'icon.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print('ok')
