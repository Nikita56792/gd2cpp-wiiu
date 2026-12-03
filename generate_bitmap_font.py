#!/usr/bin/env python3
"""Generate 16x16 CP1252 bitmap font atlas for Wii U UI renderer.

Output format matches ports/wiiu/src/ui/ui_renderer.h expectations:
- 128x128 image
- 16x16 grid
- each glyph 8x8 px
- magenta background (255, 0, 255) as transparent color key
"""

from __future__ import annotations

import argparse
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate bitmap font atlas (BMP)")
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("content/ui/font.bmp"),
        help="Output BMP path",
    )
    parser.add_argument(
        "--font",
        type=Path,
        default=Path("fonts/DOTMATRI.TTF"),
        help="Source TTF/OTF font path",
    )
    parser.add_argument("--cell", type=int, default=8, help="Glyph cell size in pixels")
    parser.add_argument("--font-size", type=int, default=8, help="Truetype point size")
    return parser.parse_args()


def load_font(font_path: Path, font_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path.exists():
        try:
            return ImageFont.truetype(str(font_path), size=font_size)
        except Exception:
            pass
    return ImageFont.load_default()


def main() -> None:
    args = parse_args()

    cell = args.cell
    cols = 16
    rows = 16
    width = cols * cell
    height = rows * cell

    bg = (255, 0, 255)
    fg = (255, 255, 255)

    atlas = Image.new("RGB", (width, height), bg)
    draw = ImageDraw.Draw(atlas)
    font = load_font(args.font, args.font_size)

    for code in range(256):
        # Keep C0 controls and DEL empty to avoid noisy artifacts.
        if code < 32 or code == 127:
            continue

        ch = bytes([code]).decode("cp1252", errors="replace")
        if not ch.strip():
            continue

        col = code % cols
        row = code // cols
        x0 = col * cell
        y0 = row * cell

        left, top, right, bottom = draw.textbbox((0, 0), ch, font=font)
        tw = right - left
        th = bottom - top

        tx = x0 + max(0, (cell - tw) // 2) - left
        ty = y0 + max(0, (cell - th) // 2) - top

        draw.text((tx, ty), ch, font=font, fill=fg)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    atlas.save(args.output, format="BMP")
    print(f"Generated: {args.output} ({width}x{height})")


if __name__ == "__main__":
    main()
