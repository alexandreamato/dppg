#!/usr/bin/env python3
"""Draws the application icon and writes dppg.icns (macOS) and dppg.ico (Windows).

    python scripts/make_icon.py

The picture is the D-PPG curve itself: the rise during the exercise and the
refilling back to the baseline. Needs Pillow; the .icns also needs macOS
(iconutil).
"""
import math
import os
import shutil
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFilter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZE = 1024
SCALE = 3                      # drawn larger and reduced, for smooth edges
S = SIZE * SCALE

TOP = (22, 58, 112)            # deep blue
BOTTOM = (18, 168, 160)        # teal
CURVE = (255, 255, 255)
ACCENT = (255, 196, 87)        # the peak


def rounded_mask(box, radius):
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    return mask


def curve_points(x0, x1, y_base, height):
    """Rest, rise during the exercise, exponential refilling."""
    points = []
    n = 2400
    for i in range(n + 1):
        t = i / n
        if t < 0.08:
            y = 0.0
        elif t < 0.40:
            u = (t - 0.08) / 0.32
            y = 0.5 - 0.5 * math.cos(math.pi * u ** 0.9)      # eased rise
        else:
            y = math.exp(-(t - 0.40) / 0.16)
        points.append((x0 + t * (x1 - x0), y_base - max(y, 0.0) * height))
    return points


def draw_icon():
    margin = int(S * 0.098)                       # macOS icons sit inside the canvas
    box = (margin, margin, S - margin, S - margin)
    radius = int((S - 2 * margin) * 0.2237)

    # background gradient
    gradient = Image.new("RGB", (1, S))
    for y in range(S):
        t = min(1.0, max(0.0, (y - margin) / (S - 2 * margin)))
        gradient.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(TOP, BOTTOM)))
    background = gradient.resize((S, S))
    plate = rounded_mask(box, radius)

    icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))

    # soft shadow under the plate
    shadow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    offset = int(S * 0.012)
    shadow_mask = rounded_mask((box[0], box[1] + offset, box[2], box[3] + offset), radius)
    shadow.paste((0, 0, 0, 110), mask=shadow_mask)
    icon.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(S * 0.012)))
    icon.paste(background, mask=plate)

    art = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(art)

    x0, x1 = box[0] + S * 0.085, box[2] - S * 0.085
    y_base = box[1] + (box[3] - box[1]) * 0.74
    height = (box[3] - box[1]) * 0.50

    # faint grid, like the paper of the device's printout
    for k in range(1, 4):
        y = y_base - height * k / 3
        draw.line([(x0, y), (x1, y)], fill=(255, 255, 255, 34), width=max(1, S // 400))
    # baseline, dashed
    dash = S * 0.022
    x = x0
    while x < x1:
        draw.line([(x, y_base), (min(x + dash, x1), y_base)],
                  fill=(255, 255, 255, 120), width=max(2, S // 260))
        x += dash * 1.8

    points = curve_points(x0, x1, y_base, height)

    # area under the curve
    area = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(area).polygon(points + [(x1, y_base), (x0, y_base)],
                                 fill=(255, 255, 255, 46))
    art.alpha_composite(area)
    draw = ImageDraw.Draw(art)

    # glow, then the curve
    # The stroke is stamped as overlapping discs: a wide polyline leaves
    # ragged joints, discs give a smooth round line.
    def stroke(target, radius, fill):
        d = ImageDraw.Draw(target)
        for px, py in points:
            d.ellipse([px - radius, py - radius, px + radius, py + radius], fill=fill)

    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    stroke(glow, S * 0.024, (255, 255, 255, 120))
    art.alpha_composite(glow.filter(ImageFilter.GaussianBlur(S * 0.018)))
    stroke(art, S * 0.0165, CURVE + (255,))
    draw = ImageDraw.Draw(art)

    # the peak: where the refilling time starts to count
    px, py = max(points, key=lambda p: -p[1])
    r = S * 0.036
    draw.ellipse([px - r, py - r, px + r, py + r], fill=ACCENT + (255,),
                 outline=(255, 255, 255, 255), width=int(S * 0.010))

    # keep the art inside the plate, then a light sheen on the top half
    icon.alpha_composite(Image.composite(art, Image.new("RGBA", (S, S), (0, 0, 0, 0)), plate))
    sheen = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).ellipse([box[0] - S * 0.3, box[1] - S * 0.80,
                                   box[2] + S * 0.3, box[1] + S * 0.22],
                                  fill=(255, 255, 255, 30))
    sheen = sheen.filter(ImageFilter.GaussianBlur(S * 0.05))
    icon.alpha_composite(Image.composite(sheen, Image.new("RGBA", (S, S), (0, 0, 0, 0)), plate))

    return icon.resize((SIZE, SIZE), Image.LANCZOS)


def main():
    icon = draw_icon()
    icon.save(os.path.join(ROOT, "dppg.ico"),
              sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print("wrote dppg.ico")

    if sys.platform != "darwin" or not shutil.which("iconutil"):
        print("dppg.icns not written (needs macOS iconutil)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, "dppg.iconset")
        os.mkdir(iconset)
        for size in (16, 32, 128, 256, 512):
            icon.resize((size, size), Image.LANCZOS).save(
                os.path.join(iconset, f"icon_{size}x{size}.png"))
            icon.resize((size * 2, size * 2), Image.LANCZOS).save(
                os.path.join(iconset, f"icon_{size}x{size}@2x.png"))
        subprocess.run(["iconutil", "-c", "icns", iconset,
                        "-o", os.path.join(ROOT, "dppg.icns")], check=True)
    print("wrote dppg.icns")


if __name__ == "__main__":
    main()
