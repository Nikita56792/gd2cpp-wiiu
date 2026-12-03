#!/usr/bin/env python3
"""Build bitmap font atlases for Wii U runtime from layout font usage."""

from __future__ import annotations

import argparse
import math
import shlex
import struct
import hashlib
import csv
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from fontTools.ttLib import TTFont
from export_localization import source_rows


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build UI font atlases for Wii U runtime")
    parser.add_argument(
        "--layouts",
        nargs="+",
        required=True,
        help="layout files to scan for ui_node font usage",
    )
    parser.add_argument(
        "--output-dir",
        default="ports/wiiu/content/assets/fonts",
        help="output directory for generated atlases",
    )
    parser.add_argument(
        "--project-root",
        default=".",
        help="project root for resolving res:// font paths",
    )
    return parser.parse_args()


def sanitize_font_key(font_path: str, font_size: int) -> str:
    stem = Path(font_path).with_suffix("").as_posix().lower()
    out_chars: list[str] = []
    prev_underscore = False
    for ch in stem:
        if ch.isalnum():
            out_chars.append(ch)
            prev_underscore = False
        else:
            if not prev_underscore:
                out_chars.append("_")
                prev_underscore = True
    key = "".join(out_chars).strip("_")
    return f"{key}__{font_size}"


def collect_font_usage(layout_paths: list[Path]) -> dict[tuple[str, int], set[str]]:
    usage: dict[tuple[str, int], set[str]] = {}
    default_charset = {chr(code) for code in range(32, 127)}
    default_charset.update(chr(code) for code in range(160, 256))
    default_charset.update(chr(code) for code in range(0x0400, 0x0500))
    default_charset.update({"…", "•", "‘", "’", "“", "”", "–", "—", "№"})
    project = Path(__file__).resolve().parents[2]
    with (project / "localization/Buckshot Roulette - Localization Sheet - Sheet47.csv").open(encoding="utf-8-sig", newline="") as stream:
        dialogue_rows = list(csv.DictReader(stream))
    merged_rows, locales = source_rows(project)
    translations = {row["key"]: [row.get(locale) or row.get("EN") or row["key"] for locale in locales] for row in merged_rows}
    translated_chars = set("".join(value or "" for row in dialogue_rows for key,value in row.items() if key != "key"))

    def include_translations(font_path: str, font_size: int, text: str) -> None:
        charset = usage.setdefault((font_path, font_size), set(default_charset))
        charset.update(text)
        # Small UI fonts also carry dynamic dialogue, descriptions and results.
        # Large physical displays only need their translated captions and win
        # messages; avoid an enormous CJK atlas on a 232px nameplate.
        for value in translations.get(text, []): charset.update(value or "")
        if font_size <= 77:
            charset.update(translated_chars)
        else:
            for key in (text, "PLAYERWIN" if "DOTMATRI" in font_path else text):
                for value in translations.get(key, []): charset.update(value or "")
        charset.difference_update({"\r", "\n", "\t"})

    for layout_path in layout_paths:
        if not layout_path.exists():
            continue
        for raw_line in layout_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or not line.startswith(("ui_node ", "node3d ")):
                continue
            try:
                tokens = shlex.split(line)
            except ValueError:
                continue
            if tokens[0] == "node3d":
                if len(tokens) < 19 or tokens[15] != "Label3D":
                    continue
                text, font_path, font_size = tokens[16], tokens[17], int(tokens[18])
                if font_path:
                    include_translations(font_path, font_size, text)
                continue
            if len(tokens) < 35:
                continue
            try:
                font_size = int(float(tokens[29]))
            except ValueError:
                continue
            text = tokens[33]
            font_path = tokens[34]
            if not font_path:
                continue
            include_translations(font_path, font_size, text)

    return usage


@lru_cache(maxsize=None)
def font_codepoints(path: Path) -> frozenset[int]:
    with TTFont(path) as font:
        return frozenset(font.getBestCmap() or {})


def fallback_fonts(font_path: Path) -> list[Path]:
    fonts = Path(__file__).resolve().parents[2] / "fonts"
    candidates = []
    if font_path.name == "fake receipt.otf": candidates.append(fonts / "Fake Receipt Cyr Ver2_2.ttf")
    if font_path.name == "DOTMATRI.TTF": candidates.append(fonts / "DOTMATRI Ver2_2.ttf")
    candidates.append(fonts / "unifont.otf")
    return [path for path in candidates if path != font_path and path.is_file()]


def build_atlas(font_path: Path, font_size: int, chars: list[str], output_base: Path) -> None:
    font = ImageFont.truetype(str(font_path), font_size)
    ascent, descent = font.getmetrics()
    padding = 2
    line_height = ascent + descent + padding * 2
    probe = ImageDraw.Draw(Image.new("L", (4,4)))
    glyphs, unique = [], {}
    families = [(font_path, font)] + [(path, ImageFont.truetype(str(path), font_size)) for path in fallback_fonts(font_path)]
    # Pack only actual glyph rectangles. Identical missing-glyph boxes share one
    # bitmap, preserving every codepoint, bearing and advance exactly.
    for ch in chars:
        glyph_path, glyph_font = next(((path, candidate) for path, candidate in families if ord(ch) in font_codepoints(path)), families[0])
        bbox = glyph_font.getbbox(ch, anchor="ls") or (0,-ascent,font_size,0)
        w,h = max(0,bbox[2]-bbox[0]),max(0,bbox[3]-bbox[1])
        bitmap = Image.new("L",(max(1,w),max(1,h)),0)
        ImageDraw.Draw(bitmap).text((-bbox[0],-bbox[1]),ch,font=glyph_font,fill=255,anchor="ls")
        digest=(bitmap.size,hashlib.sha256(bitmap.tobytes()).digest())
        entry=unique.setdefault(digest,{'bitmap':bitmap,'w':w,'h':h})
        advance=float(probe.textlength(ch,font=glyph_font))
        glyphs.append((ch,entry,advance,bbox[0],bbox[1],w,h,glyph_path))
    area=sum((v['bitmap'].width+padding*2)*(v['bitmap'].height+padding*2) for v in unique.values())
    width=min(2048,max(256,2**math.ceil(math.log2(max(1,math.sqrt(area))))))
    width=max(width,max(v['bitmap'].width+padding*2 for v in unique.values()))
    x=y=row_height=0
    for entry in sorted(unique.values(),key=lambda v:v['bitmap'].height,reverse=True):
        tile=entry['bitmap']; tw,th=tile.width+padding*2,tile.height+padding*2
        if x+tw>width: x=0; y+=row_height; row_height=0
        entry['x'],entry['y']=x+padding,y+padding
        x+=tw; row_height=max(row_height,th)
    alpha=Image.new("L",(width,max(1,y+row_height)),0)
    for entry in unique.values(): alpha.paste(entry['bitmap'],(entry['x'],entry['y']))
    lines=["font_atlas 1",f"line_height {line_height}",f"baseline {padding+ascent}"]
    project = Path(__file__).resolve().parents[2]
    for ch,entry,advance,bx,by,w,h,glyph_path in glyphs:
        lines.append(f"glyph {ord(ch)} {entry['x']} {entry['y']} {w} {h} {advance:.6f} {bx} {by}")
        lines.append(f"glyph_source {ord(ch)} {glyph_path.relative_to(project).as_posix()}")
    output_base.parent.mkdir(parents=True,exist_ok=True)
    rgba=Image.new("RGBA",alpha.size,(255,255,255,0)); rgba.putalpha(alpha)
    rgba.save(output_base.with_suffix(".tga"))
    output_base.with_suffix(".r8").write_bytes(b"OBR8"+struct.pack(">II",*alpha.size)+alpha.tobytes())
    output_base.with_suffix(".fontatlas").write_text("\n".join(lines)+"\n",encoding="utf-8")


def main() -> None:
    args = parse_args()
    project_root = Path(args.project_root).resolve()
    output_dir = (project_root / args.output_dir).resolve()
    layout_paths = [(project_root / layout).resolve() for layout in args.layouts]

    usage = collect_font_usage(layout_paths)
    for (font_rel, font_size), charset in sorted(usage.items(), key=lambda item: (item[0][0], item[0][1])):
        font_abs = (project_root / font_rel).resolve()
        if not font_abs.exists():
            raise FileNotFoundError(f"Source font is missing: {font_rel}")
        key = sanitize_font_key(font_rel, font_size)
        build_atlas(font_abs, font_size, sorted(charset, key=ord), output_dir / key)
        print(f"[build_font_atlases] {font_rel} size={font_size} -> {key}")


if __name__ == "__main__":
    main()
