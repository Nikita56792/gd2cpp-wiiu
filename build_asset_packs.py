#!/usr/bin/env python3
"""Build scene-grouped, LZ4-compressed OBPK v2 asset packs for fast Wii U FSA loading."""
from __future__ import annotations

import argparse
import os
import re
import shlex
import struct
import subprocess
import tempfile
from pathlib import Path

ALIGN = 4
MAX_PACK_BYTES = 0x7FFF0000

SCENE_BUCKETS = [
    (0, ["menu.layout"]),
    (1, ["main.layout"]),
    (2, ["prefab_shell.layout", "prefab_item_"]),
    (3, ["mp_lobby.layout"]),
    (4, ["mp_main.layout"]),
    (5, [
        "prefab_user_instance_main_1.layout",
        "prefab_main_hand_instance_scene.layout",
        "prefab_mp_",
        "prefab_single_shell_instance.layout",
        "prefab_blood_instance.layout",
        "prefab_smoke_instance.layout",
        "prefab_machine_item_remover.layout",
        "prefab_lobby_result.layout",
        "prefab_custom_",
    ]),
    (6, ["heaven.layout", "death.layout", "win.layout"]),
]


def sanitize_font_key(font_res_path: str, font_size: int) -> str:
    stem = font_res_path
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    out = []
    last_under = False
    for ch in stem:
        if ch.isalnum():
            out.append(ch.lower())
            last_under = False
        elif not last_under:
            out.append("_")
            last_under = True
    s = "".join(out).strip("_")
    return f"{s}__{font_size}"


def mesh_texture_stem(mesh_path: Path) -> str | None:
    data = mesh_path.read_bytes()
    if len(data) < 32:
        return None
    verts, idxs = struct.unpack(">II", data[:8])
    end = 32 + verts * 36 + idxs * 2
    if end >= len(data):
        return None
    tail = data[end:].split(b"\0", 1)[0].decode("utf-8", errors="ignore").strip()
    if not tail:
        return None
    return Path(tail.replace("\\", "/")).stem.lower()


def main_layout_phase_for_path(node_path: str) -> int:
    top = node_path.split("/", 1)[0]
    if top in ("restroom_CLUB", "intro parent", "Camera", "WorldEnvironment",
               "main", "standalone managers", "light parent", "bracket selection 3d_waiver"):
        return 0
    if top in ("backroom main parent", "backroom visual parent", "backroom blockout6",
               "backroom upper cables1", "smoking dude"):
        return 1
    if top in ("player vehicle parent", "player vehicle backdrop parent"):
        return 3
    return 2


def classify_scene_buckets(scenes_dir: Path, meshes_dir: Path) -> tuple[dict[str, tuple[int, int]], dict[str, tuple[int, int]], dict[str, tuple[int, int]], dict[str, tuple[int, int]]]:
    mesh_bucket: dict[str, tuple[int, int]] = {}
    skin_bucket: dict[str, tuple[int, int]] = {}
    tex_bucket: dict[str, tuple[int, int]] = {}
    font_bucket: dict[str, tuple[int, int]] = {}

    def record(table: dict[str, tuple[int, int]], key: str, rank: tuple[int, int]) -> None:
        prev = table.get(key)
        if prev is None or rank < prev:
            table[key] = rank

    mesh_tex_cache: dict[str, str | None] = {}
    # Smoke particle texture is preloaded in main.layout Phase 0 for full hardware tiling.
    record(tex_bucket, "364f98b678c386f0", (1, 0))
    layouts = sorted(scenes_dir.glob("*.layout"))
    for bucket, patterns in SCENE_BUCKETS:
        matched = [
            lp for lp in layouts
            if any(lp.name == pat or (pat.endswith("_") and lp.name.startswith(pat)) for pat in patterns)
        ]
        for lp in matched:
            is_main = (lp.name == "main.layout")
            txt = lp.read_text(encoding="utf-8", errors="replace")
            for raw_line in txt.splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                phase = 0
                if is_main:
                    try:
                        toks = shlex.split(line)
                    except ValueError:
                        toks = []
                    if len(toks) >= 2:
                        if toks[0] in ("mesh_instance", "ui_node", "node3d", "skin_bind", "node"):
                            phase = main_layout_phase_for_path(toks[1])
                        elif toks[0] == "environment":
                            phase = 0
                        else:
                            phase = 2
                rank = (bucket, phase)
                for m in re.findall(r"([A-Za-z0-9_.\-]+\.mesh)", line):
                    k = m.lower()
                    record(mesh_bucket, k, rank)
                    if k not in mesh_tex_cache:
                        mp = meshes_dir / m
                        mesh_tex_cache[k] = mesh_texture_stem(mp) if mp.is_file() else None
                    tstem = mesh_tex_cache[k]
                    if tstem:
                        record(tex_bucket, tstem, rank)
                for s in re.findall(r"([A-Za-z0-9_.\-]+\.skin)", line):
                    record(skin_bucket, s.lower(), rank)
                for t in re.findall(r"[A-Za-z0-9_.\-/]+\.(?:bmp|tga|gxt|png|ctex)", line, re.I):
                    tstem = Path(t.replace("\\", "/")).stem.lower()
                    if tstem:
                        record(tex_bucket, tstem, rank)
                if line.startswith(("ui_node ", "node3d ")):
                    try:
                        tokens = shlex.split(line)
                    except ValueError:
                        continue
                    font_path = ""
                    font_size = 0
                    if tokens[0] == "node3d" and len(tokens) >= 19 and tokens[15] == "Label3D":
                        font_path, font_size = tokens[17], int(tokens[18])
                    elif tokens[0] == "ui_node" and len(tokens) >= 35 and tokens[34]:
                        try:
                            font_size = int(float(tokens[29]))
                            font_path = tokens[34]
                        except ValueError:
                            font_path = ""
                    if font_path and font_size > 0:
                        fkey = sanitize_font_key(font_path, font_size).lower()
                        record(font_bucket, fkey, rank)
    return mesh_bucket, skin_bucket, tex_bucket, font_bucket


def ensure_lz4_helper(tools_dir: Path) -> Path:
    src = tools_dir / "lz4_pack_helper.cpp"
    exe = tools_dir / "build" / "lz4_pack_helper"
    exe.parent.mkdir(parents=True, exist_ok=True)
    if not exe.is_file() or exe.stat().st_mtime < src.stat().st_mtime:
        cxx = os.environ.get("CXX", "clang++")
        subprocess.run([cxx, "-O3", "-std=c++17", str(src), "-o", str(exe)], check=True)
    return exe


def write_pack_v2(helper_exe: Path, items: list[tuple[tuple, str, Path, bool]], out_path: Path) -> None:
    ordered = sorted(items, key=lambda it: (it[0], it[1]))
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".plan", delete=False) as tf:
        plan_path = Path(tf.name)
        tf.write(f"{out_path}\n{ALIGN}\n")
        for _sort_key, key, fpath, try_comp in ordered:
            comp_flag = "1" if try_comp else "0"
            tf.write(f"{comp_flag}\t{key}\t{fpath}\n")
    try:
        subprocess.run([str(helper_exe), str(plan_path)], check=True)
    finally:
        plan_path.unlink(missing_ok=True)


def collect_referenced_runtime_assets(
    project_root: Path,
    scenes_dir: Path,
    assets_dir: Path,
) -> tuple[set[str], set[str]]:
    """Return (referenced_mesh_names_lower, referenced_tex_stems_lower) across all runtime inputs."""
    meshes_dir = assets_dir / "meshes"
    tex_dir = assets_dir / "textures"
    all_tex_stems = {p.stem.lower() for p in tex_dir.iterdir() if p.is_file()} if tex_dir.is_dir() else set()

    ref_meshes: set[str] = set()
    ref_tex_stems: set[str] = {"364f98b678c386f0"}  # cigarette smoke particle texture

    def scan_text(txt: str) -> None:
        for m in re.findall(r"([A-Za-z0-9_.\-]+\.mesh)", txt):
            ref_meshes.add(m.lower())
        for t in re.findall(r"([A-Za-z0-9_.\-/ ]+\.(?:bmp|tga|gxt|png|ctex|jpg|jpeg))", txt, re.I):
            base = t.replace("\\", "/").rsplit("/", 1)[-1]
            stem = Path(base).stem.lower()
            if stem:
                ref_tex_stems.add(stem)
        # Also catch extensionless quoted texture stems in C++ / layouts / resources.
        for q in re.findall(r'"([^"\r\n]{2,160})"', txt):
            base = q.replace("\\", "/").rsplit("/", 1)[-1]
            stem = Path(base).stem.lower()
            if stem in all_tex_stems:
                ref_tex_stems.add(stem)

    if scenes_dir.is_dir():
        for ext in ("*.layout", "*.autoplay"):
            for p in sorted(scenes_dir.glob(ext)):
                scan_text(p.read_text(encoding="utf-8", errors="replace"))

    res_dir = scenes_dir.parent / "resources"
    if res_dir.is_dir():
        for p in sorted(res_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() not in (".bin", ".dat", ".gxt", ".r8"):
                scan_text(p.read_text(encoding="utf-8", errors="replace"))

    src_dir = project_root / "ports/wiiu/src"
    if src_dir.is_dir():
        for ext in ("*.h", "*.cpp"):
            for p in sorted(src_dir.rglob(ext)):
                scan_text(p.read_text(encoding="utf-8", errors="replace"))

    # Add every texture embedded inside any referenced .mesh file.
    if meshes_dir.is_dir():
        mesh_lookup = {p.name.lower(): p for p in meshes_dir.glob("*.mesh")}
        for mname in sorted(ref_meshes):
            mp = mesh_lookup.get(mname)
            if mp is not None:
                tstem = mesh_texture_stem(mp)
                if tstem:
                    ref_tex_stems.add(tstem)

    return ref_meshes, ref_tex_stems


def build_packs(
    assets: Path,
    scenes: Path,
    *,
    out_dir: Path | None = None,
    prune_unreferenced: bool = False,
    project_root: Path | None = None,
    only_prunable: bool = False,
) -> None:
    tools_dir = Path(__file__).resolve().parent
    root = project_root or tools_dir.parents[1]
    target_dir = (out_dir or assets).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    helper_exe = ensure_lz4_helper(tools_dir)
    mesh_b, skin_b, tex_b, font_b = classify_scene_buckets(scenes, assets / "meshes")

    ref_meshes: set[str] | None = None
    ref_tex_stems: set[str] | None = None
    if prune_unreferenced:
        ref_meshes, ref_tex_stems = collect_referenced_runtime_assets(root, scenes, assets)

    # 1. meshes.pack — grouped by scene & phase, all LZ4-eligible
    mesh_files = []
    for p in sorted((assets / "meshes").glob("*.mesh")):
        if ref_meshes is not None and p.name.lower() not in ref_meshes:
            continue
        mesh_files.append(((mesh_b.get(p.name.lower(), (7, 0)), p.name.lower()), p.name, p, True))
    write_pack_v2(helper_exe, mesh_files, target_dir / "meshes.pack")

    if not only_prunable:
        # 2. skins.pack — grouped by scene & phase, all LZ4-eligible
        skin_files = [
            ((skin_b.get(p.name.lower(), (7, 0)), p.name.lower()), p.name, p, True)
            for p in sorted((assets / "skins").glob("*.skin"))
        ]
        write_pack_v2(helper_exe, skin_files, target_dir / "skins.pack")

        # 3. fonts.pack — grouped by scene & phase, paired (.fontatlas right before .r8), LZ4-eligible
        font_files = []
        for p in sorted((assets / "fonts").iterdir()):
            if not p.is_file():
                continue
            ext = p.suffix.lower()
            if ext not in (".r8", ".fontatlas"):
                continue
            stem = p.stem.lower()
            b = font_b.get(stem, (7, 0))
            order_in_pair = 0 if ext == ".fontatlas" else 1
            font_files.append(((b, stem, order_in_pair), p.name, p, True))
        write_pack_v2(helper_exe, font_files, target_dir / "fonts.pack")

    # 4. textures.pack — grouped by scene & phase, all LZ4-eligible
    tex_dir = assets / "textures"
    gxt_stems = {p.stem.lower() for p in tex_dir.glob("*.gxt")}
    tex_files = []
    for p in sorted(tex_dir.iterdir()):
        if not p.is_file():
            continue
        ext = p.suffix.lower()
        stem = p.stem.lower()
        if ref_tex_stems is not None and stem not in ref_tex_stems:
            continue
        if ext == ".gxt" or (ext in (".bmp", ".tga") and stem not in gxt_stems):
            b = tex_b.get(stem, (7, 0))
            tex_files.append(((b, p.name.lower()), p.name, p, True))
    write_pack_v2(helper_exe, tex_files, target_dir / "textures.pack")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets-dir", default="ports/wiiu/content/assets")
    parser.add_argument("--scenes-dir", default="ports/wiiu/content/scenes")
    parser.add_argument("--out-dir", default=None, help="Optional alternate output directory for .pack files")
    parser.add_argument("--prune-unreferenced", action="store_true",
                        help="Omit unreferenced meshes/textures when building release packs")
    args = parser.parse_args()

    tools_dir = Path(__file__).resolve().parent
    root = tools_dir.parents[1]
    assets = (root / args.assets_dir).resolve()
    scenes = (root / args.scenes_dir).resolve()
    out_dir = (root / args.out_dir).resolve() if args.out_dir else None
    build_packs(assets, scenes, out_dir=out_dir, prune_unreferenced=args.prune_unreferenced, project_root=root)


if __name__ == "__main__":
    main()

