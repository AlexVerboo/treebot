"""Renders the howto infographics (howto_art/*.html → static/howto/*.png).

Run it by hand after editing an HTML file (needs Playwright with Chromium):
    pip install playwright && playwright install chromium
    python make_howto.py
The PNGs are committed; the bot and the site only serve them (howto! and /howto).
"""
import pathlib

from PIL import Image

ROOT = pathlib.Path(__file__).parent
SRC = ROOT / "howto_art"
OUT = ROOT / "static" / "howto"


def main():
    from playwright.sync_api import sync_playwright
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1080, "height": 1200})
        for html in sorted(SRC.glob("*.html")):
            png = OUT / f"{html.stem}.png"
            page.goto(html.resolve().as_uri())
            page.wait_for_load_state("networkidle")
            page.screenshot(path=str(png), full_page=True)
            # Smaller file for GroupMe and phones: same pixels, palette-free optimize
            Image.open(png).convert("RGB").save(png, optimize=True)
            print(f"{png.relative_to(ROOT)}: {png.stat().st_size // 1024} KB")
        browser.close()


if __name__ == "__main__":
    main()
