#!/usr/bin/env python3
"""Convert and deduplicate texture assets for Wii U runtime."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from PIL import Image

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".tga", ".webp"}


@dataclass
class TextureRecord:
    source: str
    output: str
    status: str
    hash: str
    width: int
    height: int
    resized: bool


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert texture assets for Wii U")
    parser.add_argument(
        "--inputs",
        nargs="+",
        default=[
            "textures", "materials", "models", ".assets/models", "misc",
            "multiplayer/textures", "multiplayer/materials", "multiplayer/models",
            "multiplayer/misc", "multiplayer/instances",
        ],
        help="Input directories to scan recursively",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("ports/wiiu/content/assets/textures"),
        help="Output texture directory",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tools/wiiu_port/build/textures_manifest.json"),
        help="Output manifest path",
    )
    parser.add_argument(
        "--max-size",
        type=int,
        default=256,
        help="Clamp max edge for exported textures",
    )
    return parser.parse_args()


def iter_image_files(paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for base in paths:
        if base.is_file() and base.suffix.lower() in IMAGE_EXTS:
            files.append(base)
            continue
        if not base.exists() or not base.is_dir():
            continue
        for path in base.rglob("*"):
            if path.is_file() and path.suffix.lower() in IMAGE_EXTS:
                files.append(path)
    files.sort()
    return files


def hash_rgba(image: Image.Image) -> str:
    digest = hashlib.sha256()
    digest.update(f"{image.width}x{image.height}".encode("utf-8"))
    digest.update(image.tobytes())
    return digest.hexdigest()


def has_transparency(image: Image.Image) -> bool:
    if image.mode != "RGBA":
        image = image.convert("RGBA")
    alpha = image.getchannel("A")
    lo, hi = alpha.getextrema()
    return lo < 255 or hi < 255


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]

    input_dirs = [project_root / item for item in args.inputs]
    output_dir = (project_root / args.output).resolve()
    manifest_path = (project_root / args.manifest).resolve()

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    start_time = time.time()

    files = iter_image_files(input_dirs)
    dedup_map: dict[str, str] = {}
    records: list[TextureRecord] = []

    resized_count = 0
    duplicate_count = 0
    unique_count = 0
    errors: list[dict[str, str]] = []

    # Boot/publisher/developer logos (the Critical Reflex "CR" gear, Sandbox
    # Strategies, Arcus, Freesound, the Buckshot title) are shown large/fullscreen,
    # so the global 256 clamp makes them look low-res. Keep these at a higher
    # resolution. Match by filename hint (lower-cased).
    high_res_hints = (
        "logo", "title_buckshot", "klubnika", "gear",
        "cr white", "critical", "reflex",
    )
    high_res_max = max(args.max_size, 1024)

    # The boot/company splash images (Critical Reflex "CR gear" + 1503Dev) are shown
    # FULL-SCREEN at startup, so keep them at their native resolution (source is
    # 1920x1080) — 1024 looked blurry/low-res upscaled onto the TV.
    # The original menu's full-screen developer emblem is named "ratchet",
    # not "logo"/"splash". Its 1920x1080 pixels must survive the same export.
    fullscreen_hints = ("splash", "ratchet 1080", "stars")
    fullscreen_max = max(args.max_size, 1920)

    for src in files:
        rel_src = src.relative_to(project_root).as_posix()
        try:
            with Image.open(src) as img_src:
                img = img_src.convert("RGBA")
                resized = False
                name_lc = src.name.lower()
                if any(h in name_lc for h in fullscreen_hints):
                    effective_max = fullscreen_max
                elif any(h in name_lc for h in high_res_hints):
                    effective_max = high_res_max
                else:
                    effective_max = args.max_size
                if max(img.size) > effective_max:
                    img.thumbnail((effective_max, effective_max), Image.Resampling.LANCZOS)
                    resized = True
                    resized_count += 1

                digest = hash_rgba(img)
                out_name = f"{digest[:16]}.png"
                out_path = output_dir / out_name

                if digest in dedup_map:
                    duplicate_count += 1
                    records.append(
                        TextureRecord(
                            source=rel_src,
                            output=dedup_map[digest],
                            status="duplicate",
                            hash=digest,
                            width=img.width,
                            height=img.height,
                            resized=resized,
                        )
                    )
                    continue

                img.save(out_path, format="PNG", optimize=True)
                rel_out = out_path.relative_to(project_root).as_posix()
                dedup_map[digest] = rel_out
                unique_count += 1

                # Also save a name-preserved BMP so the runtime can find it by original basename.
                bmp_out_name = src.stem + ".bmp"
                bmp_out_path = output_dir / bmp_out_name
                img.save(bmp_out_path, format="BMP")

                # Preserve alpha-bearing textures in TGA too; the runtime prefers
                # these over BMP because SDL_LoadBMP discards transparency.
                if has_transparency(img):
                    tga_out_name = src.stem + ".tga"
                    tga_out_path = output_dir / tga_out_name
                    img.save(tga_out_path, format="TGA")

                records.append(
                    TextureRecord(
                        source=rel_src,
                        output=rel_out,
                        status="converted",
                        hash=digest,
                        width=img.width,
                        height=img.height,
                        resized=resized,
                    )
                )
        except Exception as exc:  # pragma: no cover
            errors.append({"source": rel_src, "error": str(exc)})

    elapsed_ms = int((time.time() - start_time) * 1000)
    manifest = {
        "generated_at_unix": int(time.time()),
        "inputs": [p.relative_to(project_root).as_posix() for p in input_dirs if p.exists()],
        "output_dir": output_dir.relative_to(project_root).as_posix(),
        "max_size": args.max_size,
        "stats": {
            "scanned": len(files),
            "unique": unique_count,
            "duplicates": duplicate_count,
            "resized": resized_count,
            "errors": len(errors),
            "elapsed_ms": elapsed_ms,
        },
        "records": [r.__dict__ for r in records],
        "errors": errors,
    }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[textures] scanned={len(files)} unique={unique_count} duplicates={duplicate_count} resized={resized_count} errors={len(errors)}")
    print(f"[textures] output={output_dir}")
    print(f"[textures] manifest={manifest_path}")


if __name__ == "__main__":
    main()
