"""Gera build/icone.ico (quadrado arredondado com nota musical e seta)."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 512
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((16, 16, S - 16, S - 16), radius=110, fill=(20, 184, 166, 255))
branco = (255, 255, 255, 255)
# nota musical
d.ellipse((120, 300, 230, 390), fill=branco)
d.rectangle((205, 110, 232, 345), fill=branco)
d.polygon([(205, 110), (330, 140), (330, 200), (232, 175)], fill=branco)
# seta pra baixo
d.rectangle((345, 230, 385, 330), fill=branco)
d.polygon([(310, 320), (420, 320), (365, 400)], fill=branco)
d.rectangle((300, 410, 430, 430), fill=branco)
out = Path(__file__).with_name("icone.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.save(Path(__file__).parent.parent / "docs" / "icone.png")
print("ok", out)
