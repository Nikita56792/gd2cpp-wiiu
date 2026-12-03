#!/usr/bin/env python3
"""Export original multiplayer scenes (mp_lobby, mp_main) through Godot's authoritative manifest."""
import argparse
import os
import json
import shlex
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
SCENES = ("mp_lobby", "mp_main")


def validate_graph(layout, manifest):
    paths = {"."}
    signals = []
    binds = []
    for line in layout.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        kind = line.split(None, 1)[0]
        if kind not in {"node", "node3d", "ui_node", "mesh_instance", "speaker", "manager", "signal_connection", "manager_bind"}:
            continue
        if kind in {"node", "node3d", "ui_node", "mesh_instance", "speaker", "manager"}:
            lexer = shlex.shlex(line, posix=True)
            lexer.whitespace_split = True
            fields = [lexer.get_token(), lexer.get_token()]
        else:
            fields = shlex.split(line)
        if fields[0] in {"node", "node3d", "ui_node", "mesh_instance", "speaker", "manager"}:
            paths.add(fields[1])
        if fields[0] == "signal_connection":
            signals.append(fields)
        if fields[0] == "manager_bind" and fields[2] in ("node", "node_array"):
            binds.append(fields)
    for record in signals:
        for path in (record[1], record[3]):
            if path not in paths:
                raise ValueError(f"Signal endpoint absent from exported graph: {path}")
    source = json.loads(manifest.read_text())
    missing = [node["path"] for node in source["nodes"] if node["path"] not in paths]
    if missing:
        raise ValueError(f"Godot nodes absent from exported graph: {missing[:8]}")
    for record in binds:
        values = record[4:] if record[2] == "node" else record[5:]
        for path in values:
            if path and path not in paths:
                raise ValueError(f"Binding {record[1]}:{record[3]} targets missing node {path}")
    print(f"[scene-graph] {manifest.stem}: {len(source['nodes'])} Godot nodes, {len(signals)} persisted signals; PASS", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", choices=SCENES, action="append")
    parser.add_argument("--godot", default=os.environ.get("GODOT_BIN") or shutil.which("godot") or
                        "/Applications/Godot.app/Contents/MacOS/Godot")
    args = parser.parse_args()
    tools = ROOT / "tools/wiiu_port"
    output = ROOT / "ports/wiiu/content/scenes"
    manifests = tools / "build/scene_manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="openbr-mp-scenes-") as temp:
        stage = Path(temp)
        for name in args.scene or SCENES:
            desktop = stage / f"{name}.json"
            with (manifests / f"{name}.log").open("w") as log:
                subprocess.run([args.godot, "--headless", "--path", str(ROOT),
                                "--script", str(tools / "export_scene_manifest.gd"),
                                "--", f"res://multiplayer/scenes/{name}.tscn", str(desktop)],
                               cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
            skin_manifest = manifests / f"{name}.skins.json"
            skin_assets = ROOT / "ports/wiiu/content/assets/skins"
            with (manifests / f"{name}.skins.log").open("w") as log:
                subprocess.run([args.godot, "--headless", "--path", str(ROOT),
                                "--script", str(tools / "export_skinned_meshes.gd"),
                                "--", f"res://multiplayer/scenes/{name}.tscn", str(skin_manifest), str(skin_assets)],
                               cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
            scene_data = json.loads(desktop.read_text())
            scene_data.update(json.loads(skin_manifest.read_text()))
            desktop.write_text(json.dumps(scene_data))
            mesh_manifest = f"tools/wiiu_port/build/embedded_meshes_{name}_manifest.json"
            prefix = f"embedded__{name}"
            commands = [
                ["convert_embedded_meshes.py", "--scene", f"multiplayer/scenes/{name}.tscn",
                 "--manifest", mesh_manifest, "--prefix", prefix],
                ["extract_main_layout.py", "--input", f"multiplayer/scenes/{name}.tscn",
                 "--output", str(stage / f"{name}.layout"), "--scene-manifest", str(desktop),
                 "--embedded-manifest", mesh_manifest, "--embedded-prefix", prefix,
                 "--scale-from-960"],
                ["extract_autoplay_animations.py", "--manifest", str(desktop),
                 "--output", str(stage / f"{name}.autoplay"), "--allow-unsupported"],
            ]
            for command in commands:
                subprocess.run([sys.executable, str(tools / command[0]), *command[1:]],
                               cwd=ROOT, check=True, timeout=300)
            validate_graph(stage / f"{name}.layout", desktop)
        for name in args.scene or SCENES:
            for suffix in ("layout", "autoplay"):
                shutil.copyfile(stage / f"{name}.{suffix}", output / f"{name}.{suffix}")
            shutil.copyfile(stage / f"{name}.json", manifests / f"{name}.json")


if __name__ == "__main__":
    main()
