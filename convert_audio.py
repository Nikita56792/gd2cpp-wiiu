#!/usr/bin/env python3
"""Convert project audio to Wii U-friendly WAV assets."""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

AUDIO_EXTS = {".ogg", ".mp3", ".wav", ".flac", ".m4a"}


@dataclass
class AudioRecord:
    source: str
    output: str
    status: str
    sample_rate: int
    channels: int


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Convert audio to WAV for Wii U")
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("audio"),
        help="Input audio root directory",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("ports/wiiu/content/assets/audio"),
        help="Output audio directory",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=Path("tools/wiiu_port/build/audio_manifest.json"),
        help="Output manifest path",
    )
    parser.add_argument(
        "--music-rate",
        type=int,
        default=22050,
        help="Sample rate for files under music/",
    )
    parser.add_argument(
        "--sfx-rate",
        type=int,
        default=44100,
        help="Sample rate for non-music files",
    )
    return parser.parse_args()


def run_ffmpeg(src: Path, dst: Path, sample_rate: int, channels: int) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(src),
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        str(dst),
    ]
    subprocess.run(cmd, check=True)


def main() -> None:
    args = parse_args()
    project_root = Path(__file__).resolve().parents[2]

    input_root = (project_root / args.input).resolve()
    output_root = (project_root / args.output).resolve()
    manifest_path = (project_root / args.manifest).resolve()

    if not input_root.exists():
        raise SystemExit(f"Input audio directory not found: {input_root}")

    output_root.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    start_time = time.time()

    records: list[AudioRecord] = []
    errors: list[dict[str, str]] = []

    scanned = 0
    converted = 0

    files = sorted([p for p in input_root.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS])

    for src in files:
        scanned += 1
        rel_src = src.relative_to(project_root).as_posix()
        rel_in_audio = src.relative_to(input_root)

        is_music = "music" in {part.lower() for part in rel_in_audio.parts}
        sample_rate = args.music_rate if is_music else args.sfx_rate
        channels = 1 if is_music else 2

        dst = (output_root / rel_in_audio).with_suffix(".wav")
        dst.parent.mkdir(parents=True, exist_ok=True)

        try:
            run_ffmpeg(src, dst, sample_rate=sample_rate, channels=channels)
            converted += 1
            records.append(
                AudioRecord(
                    source=rel_src,
                    output=dst.relative_to(project_root).as_posix(),
                    status="converted",
                    sample_rate=sample_rate,
                    channels=channels,
                )
            )
        except Exception as exc:  # pragma: no cover
            errors.append({"source": rel_src, "error": str(exc)})

    elapsed_ms = int((time.time() - start_time) * 1000)
    manifest = {
        "generated_at_unix": int(time.time()),
        "input_dir": input_root.relative_to(project_root).as_posix(),
        "output_dir": output_root.relative_to(project_root).as_posix(),
        "stats": {
            "scanned": scanned,
            "converted": converted,
            "errors": len(errors),
            "elapsed_ms": elapsed_ms,
        },
        "records": [r.__dict__ for r in records],
        "errors": errors,
    }

    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"[audio] scanned={scanned} converted={converted} errors={len(errors)}")
    print(f"[audio] output={output_root}")
    print(f"[audio] manifest={manifest_path}")


if __name__ == "__main__":
    main()
