#!/usr/bin/env python3
"""Compile all scenes/*.layout and *.autoplay into big-endian .blayout / .bautoplay."""
from __future__ import annotations

import argparse
import os
import subprocess
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenes-dir", default="ports/wiiu/content/scenes")
    parser.add_argument("--build-dir", default="tools/wiiu_port/build")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[2]
    scenes_dir = (root / args.scenes_dir).resolve()
    build_dir = (root / args.build_dir).resolve()
    build_dir.mkdir(parents=True, exist_ok=True)

    tool_bin = build_dir / "build_binary_scenes_host"
    sources = [
        root / "tools/wiiu_port/build_binary_scenes.cpp",
        root / "ports/wiiu/src/content/layout_loader.cpp",
        root / "ports/wiiu/src/content/autoplay_loader.cpp",
    ]
    headers = [
        root / "ports/wiiu/src/content/binary_io.h",
        root / "ports/wiiu/src/content/layout_loader.h",
        root / "ports/wiiu/src/content/autoplay_loader.h",
        root / "ports/wiiu/src/content/scene_value.h",
    ]
    newest_src = max(p.stat().st_mtime_ns for p in sources + headers if p.exists())
    if not tool_bin.exists() or tool_bin.stat().st_mtime_ns < newest_src:
        cxx = os.environ.get("CXX", "clang++")
        cmd = [
            cxx, "-std=c++20", "-O2",
            "-I", str(root / "ports/wiiu/src"),
            *[str(s) for s in sources],
            "-o", str(tool_bin),
        ]
        subprocess.run(cmd, check=True)

    subprocess.run([str(tool_bin), str(scenes_dir)], check=True)


if __name__ == "__main__":
    main()
