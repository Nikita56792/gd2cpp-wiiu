#!/usr/bin/env python3
"""Compile Wii U GX2 shaders into .gsh files using latte-assembler."""

from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
from pathlib import Path


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build GX2 .gsh shaders")
    parser.add_argument("--latte-assembler", required=True, help="Path to latte-assembler")
    parser.add_argument("--shader-src-dir", required=True, help="Directory containing mesh/ui shader sources")
    parser.add_argument("--output-dir", required=True, help="Output directory for generated .gsh files")
    parser.add_argument("--amd-shader-analyzer", help="Path to GPUShaderAnalyzer.exe")
    return parser.parse_args()


def detect_shader_analyzer(explicit_path: str | None) -> Path:
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    env_path = os.environ.get("AMD_SHADER_ANALYZER")
    if env_path:
        candidates.append(Path(env_path))
    home = Path.home()
    candidates.extend(
        [
            home / ".wine-openbr/drive_c/Program Files (x86)/AMD/GPU ShaderAnalyzer/GPUShaderAnalyzer.exe",
            home / ".wine/drive_c/Program Files (x86)/AMD/GPU ShaderAnalyzer/GPUShaderAnalyzer.exe",
        ]
    )

    for candidate in candidates:
        candidate = candidate.expanduser()
        if candidate.exists():
            return candidate.resolve()

    raise FileNotFoundError("GPUShaderAnalyzer.exe not found")


def build_command(latte_assembler: Path, analyzer: Path, output_path: Path, vert_path: Path, frag_path: Path) -> list[str]:
    cmd: list[str] = []
    if sys.platform == "darwin" and platform.machine() == "arm64":
        cmd.extend(["/usr/bin/arch", "-x86_64"])
    cmd.extend(
        [
            str(latte_assembler),
            "compile",
            str(output_path),
            "--align",
            f"--vsh={vert_path}",
            f"--psh={frag_path}",
            f"--amd-shader-analyzer={analyzer}",
        ]
    )
    return cmd


def run_shader(
    latte_assembler: Path,
    analyzer: Path,
    output_path: Path,
    vert_path: Path,
    frag_path: Path,
) -> None:
    cmd = build_command(latte_assembler, analyzer, output_path, vert_path, frag_path)
    env = os.environ.copy()
    analyzer_parts = analyzer.parts
    if "drive_c" in analyzer_parts and "WINEPREFIX" not in env:
        drive_index = analyzer_parts.index("drive_c")
        env["WINEPREFIX"] = str(Path(*analyzer_parts[:drive_index]))

    subprocess.run(
        cmd,
        env=env,
        check=True,
    )
    if not output_path.exists() or output_path.stat().st_size == 0:
        raise RuntimeError(f"Shader compile produced no output: {output_path}")


def main() -> int:
    args = parse_args()

    latte_assembler = Path(args.latte_assembler).resolve()
    shader_src_dir = Path(args.shader_src_dir).resolve()
    output_dir = Path(args.output_dir).resolve()
    analyzer = detect_shader_analyzer(args.amd_shader_analyzer)
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        run_shader(
            latte_assembler,
            analyzer,
            output_dir / "mesh.gsh",
            shader_src_dir / "mesh.vert",
            shader_src_dir / "mesh.frag",
        )
        run_shader(
            latte_assembler,
            analyzer,
            output_dir / "ui.gsh",
            shader_src_dir / "ui.vert",
            shader_src_dir / "ui.frag",
        )
    except (subprocess.CalledProcessError, FileNotFoundError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return exc.returncode if isinstance(exc, subprocess.CalledProcessError) else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
