"""Builds the Trees in Space logos from the art in logo_art/ (made with Gemini, Dec 2026):

- logo_art/grid.png: 10 badges (5 x 2) with the same cyan ring, orbit and little planet and a
  different tree each -> static/logos/<tree>.png. The site shows one at random on every page
  load (app.py, logo_url): browser tab, top bar and home page.
- logo_art/pine.png: the pine badge in high resolution -> the fixed icons (static/logo.png,
  favicon.ico, favicon-32.png, apple-touch-icon.png, icon-192.png, icon-512.png,
  icon-maskable-512.png). Phones keep one fixed app icon.

Outside the badge is transparent (navy where a platform needs a full square). The badges are
found by their cyan ring, so a new grid in the same layout only needs a new grid.png.
Run: python make_logos.py   (needs Pillow, numpy, scipy)"""
import os

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

HERE = os.path.dirname(os.path.abspath(__file__))
ART = os.path.join(HERE, "logo_art")
STATIC = os.path.join(HERE, "static")
# Grid order: left to right, top row first.
TREES = ["pine", "oak", "palm", "willow", "cypress",
         "baobab", "cherry", "maple", "saguaro", "acacia"]
NAVY = (12, 20, 36)          # close to the art's background and the site's theme color (#0c1424)
LOGO_SIZE = 256              # the grid badges are ~190 px; 256 keeps them sharp on retina


def rings(img, min_size):
    """Bounding boxes (top, bottom, left, right) of the cyan rings, top row first."""
    a = np.asarray(img.convert("RGB")).astype(int)
    cyan = (a[:, :, 2] > 170) & (a[:, :, 1] > 150) & (a[:, :, 0] < 100)
    lab, _ = ndimage.label(ndimage.binary_dilation(cyan, iterations=3))
    boxes = [(s[0].start, s[0].stop, s[1].start, s[1].stop) for s in ndimage.find_objects(lab)
             if s[0].stop - s[0].start >= min_size and s[1].stop - s[1].start >= min_size]
    rows = sorted(boxes, key=lambda b: b[0])
    return sorted(rows, key=lambda b: (round(b[0] / min_size), b[2]))


def badge(img, box, size, pad=0.02):
    """The badge as a size x size RGBA image, transparent outside the ring."""
    t, b, l, r = box
    cy, cx, half = (t + b) / 2, (l + r) / 2, max(b - t, r - l) / 2
    half *= 1 + pad
    crop = img.convert("RGB").crop((round(cx - half), round(cy - half),
                                    round(cx + half), round(cy + half)))
    big = size * 4
    crop = crop.resize((big, big), Image.LANCZOS).convert("RGBA")
    mask = Image.new("L", (big, big), 0)
    inset = big * pad / (1 + pad) * 0.5
    ImageDraw.Draw(mask).ellipse((inset, inset, big - inset, big - inset), fill=255)
    crop.putalpha(mask)
    return crop.resize((size, size), Image.LANCZOS)


def save_png(img, path):
    """PNG with a 256-color palette (alpha kept): ~4x smaller, no visible change at icon sizes."""
    img.quantize(256, method=Image.Quantize.FASTOCTREE).save(path, optimize=True)


def on_navy(logo, size, scale):
    """The badge centered on a navy square, at scale of the side (for maskable/apple icons)."""
    out = Image.new("RGBA", (size, size), NAVY + (255,))
    s = round(size * scale)
    out.alpha_composite(logo.resize((s, s), Image.LANCZOS), ((size - s) // 2, (size - s) // 2))
    return out.convert("RGB")


def main():
    out_dir = os.path.join(STATIC, "logos")
    os.makedirs(out_dir, exist_ok=True)

    grid = Image.open(os.path.join(ART, "grid.png"))
    boxes = rings(grid, min_size=grid.width // 8)
    if len(boxes) != len(TREES):
        raise SystemExit(f"expected {len(TREES)} badges in grid.png, found {len(boxes)}")
    for tree, box in zip(TREES, boxes):
        save_png(badge(grid, box, LOGO_SIZE), os.path.join(out_dir, f"{tree}.png"))

    pine_art = Image.open(os.path.join(ART, "pine.png"))
    (box,) = rings(pine_art, min_size=pine_art.width // 4)
    pine = badge(pine_art, box, 1024)
    save_png(pine.resize((512, 512), Image.LANCZOS), os.path.join(STATIC, "logo.png"))
    for size, name in ((192, "icon-192.png"), (512, "icon-512.png"), (32, "favicon-32.png")):
        save_png(pine.resize((size, size), Image.LANCZOS), os.path.join(STATIC, name))
    # Maskable: launchers crop to a circle of 80% of the side; keep the ring inside it.
    save_png(on_navy(pine, 512, 0.78), os.path.join(STATIC, "icon-maskable-512.png"))
    # iOS fills transparency with black and rounds the corners itself.
    save_png(on_navy(pine, 180, 0.9), os.path.join(STATIC, "apple-touch-icon.png"))
    pine.resize((48, 48), Image.LANCZOS).save(os.path.join(STATIC, "favicon.ico"),
                                              sizes=[(16, 16), (32, 32), (48, 48)])
    print(f"{len(TREES)} logos in static/logos/ + app icons from the pine")


if __name__ == "__main__":
    main()
