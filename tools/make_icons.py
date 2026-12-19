"""Génère les icônes d'Onderra : un point d'émission et trois ondes, ambre sur encre.

    python tools/make_icons.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

OUT = Path(__file__).resolve().parent.parent / "onderra" / "static" / "icons"
INK = (13, 15, 22)
INK2 = (28, 24, 34)
AMBER = (242, 180, 76)
CREAM = (255, 236, 200)


def draw(size: int, maskable: bool = False) -> Image.Image:
    s = 4 * size  # sur-échantillonnage pour des courbes lisses
    img = Image.new("RGB", (s, s), INK)
    d = ImageDraw.Draw(img)
    # fond en dégradé radial discret
    for i in range(60, 0, -1):
        r = int(s * 0.9 * i / 60)
        c = tuple(int(INK[k] + (INK2[k] - INK[k]) * (1 - i / 60)) for k in range(3))
        d.ellipse([s * 0.5 - r, s * 0.5 - r, s * 0.5 + r, s * 0.5 + r], fill=c)
    scale = 0.80 if maskable else 1.0
    cx = cy = s / 2
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    # ondes concentriques, de plus en plus fines et pâles
    for i, (rr, ww, alpha) in enumerate(((0.17, 0.040, 255), (0.27, 0.030, 200), (0.37, 0.022, 140), (0.46, 0.015, 80))):
        r = s * rr * scale
        g.ellipse([cx - r, cy - r, cx + r, cy + r], outline=AMBER + (alpha,), width=int(s * ww * scale))
    dot = s * 0.075 * scale
    g.ellipse([cx - dot, cy - dot, cx + dot, cy + dot], fill=CREAM + (255,))
    blur = glow.filter(ImageFilter.GaussianBlur(s * 0.02))
    img = Image.alpha_composite(img.convert("RGBA"), blur)
    img = Image.alpha_composite(img, glow)
    return img.convert("RGB").resize((size, size), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for n in (1024, 512, 192, 180, 32):
        draw(n).save(OUT / f"icon-{n}.png", optimize=True)
    draw(512, maskable=True).save(OUT / "maskable-512.png", optimize=True)
    draw(32).save(OUT.parent / "favicon.png")


if __name__ == "__main__":
    main()
