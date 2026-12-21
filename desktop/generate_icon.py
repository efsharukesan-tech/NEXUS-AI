"""Generate a crisp dark-mode geometric icon for NEXUS AI (`desktop/nexus_ai.ico`).

Uses the already-installed `Pillow` library locally — zero external downloads.
Run:  .\\backend\\venv\\Scripts\\python.exe desktop\\generate_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT_PATH = Path(__file__).resolve().parent / "nexus_ai.ico"


def render_icon(size: int = 256) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Outer dark slate rounded badge with subtle cyan border
    pad = int(size * 0.06)
    radius = int(size * 0.22)
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(13, 17, 23, 255),       # #0d1117 (NEXUS ink)
        outline=(56, 189, 248, 220),   # #38bdf8 (NEXUS accent)
        width=max(2, int(size * 0.035)),
    )

    # Inner hexagonal core ring
    cx, cy = size / 2, size / 2
    r_outer = size * 0.30
    import math
    hex_pts = [
        (cx + r_outer * math.cos(math.radians(60 * i - 30)),
         cy + r_outer * math.sin(math.radians(60 * i - 30)))
        for i in range(6)
    ]
    draw.polygon(
        hex_pts,
        fill=(21, 27, 35, 255),        # #151b23 (NEXUS panel)
        outline=(56, 189, 248, 255),
        width=max(2, int(size * 0.028)),
    )

    # Stylized crisp "N" geometric strokes inside hexagon
    stroke = max(3, int(size * 0.055))
    x1, x2 = int(size * 0.37), int(size * 0.63)
    y1, y2 = int(size * 0.36), int(size * 0.64)
    draw.line([(x1, y2), (x1, y1)], fill=(248, 250, 252, 255), width=stroke)
    draw.line([(x1, y1), (x2, y2)], fill=(56, 189, 248, 255), width=stroke)
    draw.line([(x2, y2), (x2, y1)], fill=(248, 250, 252, 255), width=stroke)

    # Subtle glowing center dot accent
    dot_r = max(2, int(size * 0.03))
    draw.ellipse([cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r], fill=(56, 189, 248, 255))
    return img


def main() -> None:
    base = render_icon(256)
    base.save(
        OUT_PATH,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    print(f"Generated {OUT_PATH} ({OUT_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
