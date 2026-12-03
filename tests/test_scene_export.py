#!/usr/bin/env python3
"""Exercise the scene export contract using an original, tiny Godot scene."""
import json
import os
import shlex
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1]
SCENE = """[gd_scene load_steps=3 format=3]

[sub_resource type="Animation" id="Test"]
resource_name = "demo"
length = 2.0
tracks/0/type = "value"
tracks/0/path = NodePath("Clock:position")
tracks/0/interp = 1
tracks/0/keys = {
"times": PackedFloat32Array(0, 1),
"transitions": PackedFloat32Array(0.5, 1),
"update": 0,
"values": [Vector3(0, 0, 0), Vector3(4, 0, 0)]
}
tracks/1/type = "value"
tracks/1/path = NodePath("Clock:visible")
tracks/1/interp = 1
tracks/1/keys = {
"times": PackedFloat32Array(0, 1),
"transitions": PackedFloat32Array(1, 1),
"update": 1,
"values": [false, true]
}
tracks/2/type = "value"
tracks/2/path = NodePath("Clock:editor_only")
tracks/2/enabled = false
tracks/2/keys = {
"times": PackedFloat32Array(0),
"transitions": PackedFloat32Array(1),
"update": 0,
"values": [1]
}
tracks/3/type = "method"
tracks/3/path = NodePath("Timer")
tracks/3/keys = {
"times": PackedFloat32Array(0.75),
"transitions": PackedFloat32Array(1),
"values": [{"args": [], "method": &"stop"}]
}

[sub_resource type="AnimationLibrary" id="Library"]
_data = {
&"demo": SubResource("Test")
}

[node name="Probe" type="Node3D"]

[node name="Clock" type="Node3D" parent="."]

[node name="Timer" type="Timer" parent="."]

[node name="AnimationPlayer" type="AnimationPlayer" parent="."]
callback_mode_method = 1
libraries = {
&"": SubResource("Library")
}

[connection signal="timeout" from="Timer" to="Timer" method="stop"]
"""


class SceneExport(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name)
        self.source = self.project / "fixture.tscn"
        self.source.write_text(SCENE)
        (self.project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Scene Export Probe"\n')
        self.output = self.project / "fixture.autoplay"

    def export(self):
        return subprocess.run(
            [sys.executable, str(TOOLS / "extract_autoplay_animations.py"),
             "--input", str(self.source), "--output", str(self.output), "--strict"],
            capture_output=True, text=True, timeout=30,
        )

    def test_strict_animation_metadata_and_rejection(self):
        result = self.export()
        self.assertEqual(result.returncode, 0, result.stderr)
        previous = self.output.read_text()
        self.assertIn('"position" 3 1 "0,1" "0,0,0,4,0,0" 0 "0.5,1"', previous)
        self.assertIn('"visible" 1 1 "0,1" "0,1" 1 "1,1"', previous)
        self.assertNotIn("editor_only", previous)
        self.assertIn('method_call "Timer" 0.75 "stop" "[]"', previous)
        if binary := os.environ.get("WIIU_ANIMATION_CHECK"):
            subprocess.run([binary, str(self.output)], check=True, timeout=30)
        self.source.write_text(SCENE.replace("enabled = false", "enabled = true"))
        result = self.export()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("AnimationPlayer / demo / track 2 (Clock:editor_only)", result.stderr)
        self.assertEqual(self.output.read_text(), previous)

    def test_desktop_godot_manifest(self):
        godot = os.environ.get("GODOT_BIN") or shutil.which("godot")
        if not godot and Path("/Applications/Godot.app/Contents/MacOS/Godot").is_file():
            godot = "/Applications/Godot.app/Contents/MacOS/Godot"
        if not godot:
            self.skipTest("Godot unavailable. Set GODOT_BIN to run the manifest check.")
        output = self.project / "scene.json"
        result = subprocess.run(
            [godot, "--headless", "--path", str(self.project), "--script",
             str(TOOLS / "export_scene_manifest.gd"), "--", "res://fixture.tscn", str(output)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        data = json.loads(output.read_text())
        self.assertEqual([node["path"] for node in data["nodes"]], [".", "Clock", "Timer", "AnimationPlayer"])
        clip, = data["animations"]
        self.assertEqual(clip["target_root"], ".")
        continuous, discrete, disabled, method = clip["data"]["tracks"]
        self.assertEqual(continuous["keys"][0]["transition"], 0.5)
        self.assertEqual(discrete["update_mode"], 1)
        self.assertFalse(disabled["enabled"])
        self.assertEqual(method["target"], "Timer")
        connection, = data["scene_states"][0]["connections"]
        self.assertEqual((connection["source"], connection["signal"], connection["method"]),
                         ("Timer", "timeout", "stop"))
        effective, = data["connections"]
        self.assertEqual((effective["target"], effective["arguments"], effective["unbinds"]),
                         ("Timer", 0, 0))
        self.assertTrue(effective["valid"])
        layout = self.project / "fixture.layout"
        layout_command = [sys.executable, str(TOOLS / "extract_main_layout.py"),
                          "--input", str(self.source), "--output", str(layout),
                          "--scene-manifest", str(output)]
        exported = subprocess.run(layout_command, capture_output=True, text=True, timeout=30)
        self.assertEqual(exported.returncode, 0, exported.stderr)
        previous_layout = layout.read_text()
        self.assertIn('signal_connection "Timer" "timeout" "Timer" "stop" 0 0 0 0', previous_layout)
        effective["flags"] |= 8
        output.write_text(json.dumps(data))
        rejected_layout = subprocess.run(layout_command, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(rejected_layout.returncode, 0)
        self.assertIn("unsupported connection flags", rejected_layout.stderr)
        self.assertEqual(layout.read_text(), previous_layout)
        effective["flags"] &= ~8
        output.write_text(json.dumps(data))

        cmd = [sys.executable, str(TOOLS / "extract_autoplay_animations.py"),
               "--manifest", str(output), "--output", str(self.output)]
        converted = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertEqual(converted.returncode, 0, converted.stderr)
        previous = self.output.read_text()
        self.assertIn('method_call_values "Timer" 0.75 "stop" 0 0', previous)
        direct_output = self.project / "direct.autoplay"
        direct = subprocess.run(
            [sys.executable, str(TOOLS / "extract_autoplay_animations.py"),
             "--project", str(self.project), "--godot", godot,
             "--input", "res://fixture.tscn", "--output", str(direct_output)],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(direct.returncode, 0, direct.stderr)
        self.assertEqual(direct_output.read_text().splitlines()[2:], previous.splitlines()[2:])
        if binary := os.environ.get("WIIU_ANIMATION_CHECK"):
            subprocess.run([binary, str(self.output)], check=True, timeout=30)
        disabled["enabled"] = True
        output.write_text(json.dumps(data))
        rejected = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("demo / track 2 (Clock:editor_only)", rejected.stderr)
        self.assertEqual(self.output.read_text(), previous)

    def test_authoritative_visual_properties(self):
        godot = os.environ.get("GODOT_BIN") or shutil.which("godot") or "/Applications/Godot.app/Contents/MacOS/Godot"
        if not Path(godot).is_file(): self.skipTest("Godot unavailable")
        shutil.copyfile(TOOLS.parents[1]/"fonts/DOTMATRI.TTF", self.project/"font.ttf")
        (self.project/"scripts").mkdir(exist_ok=True)
        (self.project/"scripts/visual_fixture.gd").write_text("extends Node3D\n@export var env_final: Environment\n")
        self.source.write_text('''[gd_scene load_steps=6 format=3]
[ext_resource type="Script" path="res://scripts/visual_fixture.gd" id="Script"]
[ext_resource type="FontFile" path="res://font.ttf" id="Font"]
[sub_resource type="FontVariation" id="Variation"]
base_font = ExtResource("Font")
[sub_resource type="Environment" id="Environment"]
ambient_light_energy = 0.0
tonemap_exposure = 0.75
[sub_resource type="Environment" id="FinalEnvironment"]
background_mode = 1
adjustment_enabled = true
adjustment_brightness = 0.42
[node name="VisualFixture" type="Node3D"]
script = ExtResource("Script")
env_final = SubResource("FinalEnvironment")
[node name="Camera" type="Camera3D" parent="."]
[node name="Caption" type="Label3D" parent="."]
text = "DEALER"
font = SubResource("Variation")
font_size = 137
pixel_size = 0.003
horizontal_alignment = 2
vertical_alignment = 0
line_spacing = -6.405
[node name="LightRig" type="Node3D" parent="."]
transform = Transform3D(0, -1, 0, 1, 0, 0, 0, 0, 1, 10, 20, 30)
[node name="Lamp" type="OmniLight3D" parent="LightRig"]
transform = Transform3D(1, 0, 0, 0, 1, 0, 0, 0, 1, 2, 3, 4)
light_energy = 4.0
light_negative = true
light_cull_mask = 8
shadow_enabled = true
omni_attenuation = 1.3
[node name="WorldEnvironment" type="WorldEnvironment" parent="."]
environment = SubResource("Environment")
''')
        imported = subprocess.run([godot,"--headless","--editor","--path",str(self.project),"--import"],capture_output=True,text=True,timeout=30)
        self.assertEqual(imported.returncode,0,imported.stderr)
        manifest = self.project/"visual.json"
        exported = subprocess.run([godot,"--headless","--path",str(self.project),"--script",str(TOOLS/"export_scene_manifest.gd"),"--","res://fixture.tscn",str(manifest)],capture_output=True,text=True,timeout=30)
        self.assertEqual(exported.returncode,0,exported.stderr)
        nodes = {entry["path"]:entry for entry in json.loads(manifest.read_text())["nodes"]}
        label = nodes["Caption"]["label3d"]
        self.assertEqual((label["font_path"],label["font_size"],label["horizontal_alignment"]),("res://font.ttf",137,2))
        self.assertEqual(nodes["LightRig/Lamp"]["light"]["cull_mask"],8)
        self.assertTrue(nodes["LightRig/Lamp"]["light"]["negative"])
        layout = self.project/"visual.layout"
        converted = subprocess.run([sys.executable,str(TOOLS/"extract_main_layout.py"),"--input",str(self.source),"--output",str(layout),"--scene-manifest",str(manifest)],capture_output=True,text=True,timeout=30)
        self.assertEqual(converted.returncode,0,converted.stderr)
        content = layout.read_text()
        self.assertIn('"node" "env_final" "__environment_resources/0"', content)
        self.assertIn('environment "__environment_resources/0" 1 0.419999', content)
        self.assertIn('"Label3D" "DEALER" "font.ttf" 137',content)
        self.assertIn(' 1 8 1 1',content)
        self.assertIn('node3d "LightRig/Lamp" 1 0 0 0 1 0 0 0 1 2 3 4 1',content)
        lamp = next(shlex.split(line) for line in content.splitlines() if line.startswith('light "LightRig/Lamp"'))
        self.assertEqual([float(value) for value in lamp[2:5]], [7,22,34])
        env_line = next(line for line in content.splitlines() if line.startswith('environment "WorldEnvironment" '))
        self.assertTrue(env_line.endswith(" 0 0.75 0"),env_line)

    def test_godot_curve_parity(self):
        godot = os.environ.get("GODOT_BIN") or shutil.which("godot") or "/Applications/Godot.app/Contents/MacOS/Godot"
        binary = os.environ.get("WIIU_ANIMATION_CHECK")
        if not binary or not Path(godot).is_file():
            self.skipTest("Godot and WIIU_ANIMATION_CHECK are required")
        subprocess.run([godot, "--headless", "--path", str(self.project), "--script",
                        str(TOOLS / "tests/verify_animation_curves.gd"), "--", str(self.project)], check=True)
        manifest = self.project / "curves.json"
        subprocess.run([godot, "--headless", "--path", str(self.project), "--script",
                        str(TOOLS / "export_scene_manifest.gd"), "--", "res://curves.tscn", str(manifest)], check=True)
        subprocess.run([sys.executable, str(TOOLS / "extract_autoplay_animations.py"),
                        "--manifest", str(manifest), "--output", str(self.output)], check=True)
        subprocess.run([binary, "--curves", str(self.output), str(self.project / "samples.tsv")], check=True)


if __name__ == "__main__":
    unittest.main()
