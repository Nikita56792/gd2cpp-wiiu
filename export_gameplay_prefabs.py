#!/usr/bin/env python3
"""Export original single-player item/shell graphs without losing root meshes.

A synthetic container keeps the source root as a normal addressable node. It is
removed at instantiation. No source .tscn or original asset is modified.
"""
from pathlib import Path
import json
import os
import shutil
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT / 'tools/wiiu_port'


def main():
    sources = sorted((ROOT / 'instances').glob('item_*.tscn'))
    sources.append(ROOT / 'instances/shell.tscn')
    # Multiplayer runtime prefabs
    mp_prefabs = [
        ROOT / 'multiplayer/instances/user_instance_main_1.tscn',
        ROOT / 'multiplayer/instances/single_shell_instance.tscn',
        ROOT / 'multiplayer/instances/blood_instance.tscn',
        ROOT / 'multiplayer/instances/smoke_instance.tscn',
        ROOT / 'multiplayer/instances/lobby_result.tscn',
        ROOT / 'multiplayer/instances/custom_item_variable_properties.tscn',
        ROOT / 'multiplayer/instances/custom_sequence_properties.tscn',
        ROOT / 'multiplayer/instances/machine_item remover.tscn',
        ROOT / 'multiplayer/instances/main hand instances/main_hand_instance_scene.tscn',
    ] + sorted((ROOT / 'multiplayer/instances/item instances').glob('mp_item_*.tscn'))
    sources.extend([p for p in mp_prefabs if p.exists()])
    wrappers = TOOLS / 'build/prefab_wrappers'
    wrappers.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for source in sources:
        alias = 'prefab_' + re.sub(r'[^a-z0-9_]', '_', source.stem.lower())
        lines = source.read_text().splitlines(keepends=True)
        # Synthetic scenes must not shadow the original resource in Godot's UID
        # database. Godot imports only the real project, never these wrappers.
        lines[0] = re.sub(r' uid="[^"]+"', '', lines[0])
        (wrappers.parent / ".gdignore").touch()
        root_name = None
        result = []
        for line in lines:
            if line.startswith('[node '):
                if root_name is None:
                    root_name = re.search(r'name="([^"]+)"', line).group(1)
                    result.append('[node name="PrefabContainer" type="Node3D"]\n\n')
                    line = re.sub(r'name="[^"]+"', 'name="__prefab"', line, count=1)
                    line = line.rstrip().removesuffix(']') + ' parent="."]\n'
                else:
                    def parent(match):
                        value = match.group(1)
                        return 'parent="__prefab' + ('' if value == '.' else '/' + value) + '"'
                    line = re.sub(r'parent="([^"]+)"', parent, line)
            result.append(line)
        wrapper = wrappers / (alias + '.tscn')
        wrapper.write_text(''.join(result))
        rel = str(wrapper.relative_to(ROOT))
        mesh_manifest = f'tools/wiiu_port/build/{alias}_meshes.json'
        godot = os.environ.get("GODOT_BIN") or shutil.which("godot") or "/Applications/Godot.app/Contents/MacOS/Godot"
        canonical = wrappers.parent / (alias+".godot.json")
        attributes = wrappers.parent / (alias+".attributes.json")
        with (wrappers.parent/(alias+".godot.log")).open("w") as log:
            for exporter, target, extra in [("export_scene_manifest.gd",canonical,[]),
                ("export_skinned_meshes.gd",attributes,[str(ROOT/"ports/wiiu/content/assets/skins")])]:
                subprocess.run([godot,"--headless","--path",str(ROOT),"--script",str(TOOLS/exporter),
                    "--","res://"+rel,str(target),*extra],cwd=ROOT,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        data=json.loads(canonical.read_text());data.update(json.loads(attributes.read_text()));canonical.write_text(json.dumps(data))
        extra_layout_flags = ['--scale-from-960'] if source.relative_to(ROOT).as_posix().startswith('multiplayer/') else []
        for command in [
            ['convert_embedded_meshes.py', '--scene', rel, '--manifest', mesh_manifest, '--prefix', alias],
            ['extract_main_layout.py', '--input', rel, '--output', f'ports/wiiu/content/scenes/{alias}.layout',
             '--embedded-manifest', mesh_manifest, '--embedded-prefix', alias, '--scene-manifest', str(canonical),
             *extra_layout_flags],
            ['extract_autoplay_animations.py', '--manifest', str(canonical),
             '--output', f'ports/wiiu/content/scenes/{alias}.autoplay', '--allow-unsupported'],
        ]:
            subprocess.run([sys.executable, str(TOOLS / command[0]), *command[1:]], cwd=ROOT, check=True)
        layout_path = ROOT / f'ports/wiiu/content/scenes/{alias}.layout'
        with layout_path.open('a') as output:
            output.write(f'prefab_name "{root_name}"\n')
        manifest[source.relative_to(ROOT).as_posix()] = {'layout': alias + '.layout', 'autoplay': alias + '.autoplay', 'name': root_name}
    (ROOT / 'ports/wiiu/content/scenes/prefabs.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print(f'[prefabs] {len(manifest)} original scene graphs exported')


if __name__ == '__main__':
    main()
