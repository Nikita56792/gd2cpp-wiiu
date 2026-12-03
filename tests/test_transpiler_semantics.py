#!/usr/bin/env python3
"""Host checks for GDScript numeric semantics and the shared runtime clock."""
import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location(
    "openbr_transpiler", ROOT / "tools/wiiu_port/gd_to_cpp_transpiler.py")
TRANS = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = TRANS
SPEC.loader.exec_module(TRANS)


class NumericSemantics(unittest.TestCase):
    def test_turntable_export_parent_is_not_tree_parent(self):
        cls=TRANS.parse_file(ROOT/"multiplayer/scripts/global scripts/MP_CenterPiece.gd")
        header=TRANS.generate_header(cls)
        self.assertIn("Node* parent = nullptr",header)

    def test_return_keyword_does_not_capture_assignment_identifiers(self):
        for name in ('returning', 'return_value', 'returnToTable'):
            result=TRANS.translate_line(name+' = true')
            self.assertEqual(result, name+' = true;')
        self.assertEqual(TRANS.translate_line('return'), 'return;')
        self.assertEqual(TRANS.translate_line('return(true)'), 'return (true);')
        body='\n'.join(TRANS.translate_body([
            '\tvar returning = false', '\treturning = true',
            '\tplayerAboutToBreakFree = true', '\tif returning: return'], is_coroutine=True))
        self.assertIn('returning = true;',body)
        self.assertIn('playerAboutToBreakFree = true;',body)
        self.assertNotIn('co_return;\n\tplayerAboutToBreakFree',body)

    def test_conditional_return_has_defined_fallthrough(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"Fixture.gd"
            path.write_text("extends Node\nfunc maybe(flag):\n    if flag:\n        return true\n")
            cls=TRANS.parse_file(path)
            cpp=TRANS.generate_impl(cls,"fixture.h")
            self.assertIn("Variant Fixture::maybe",cpp)
            self.assertRegex(cpp,r"return \{\};\s*\}\s*$")

    def test_array_receiver_starts_only_actual_coroutine(self):
        with patch.object(TRANS,"_CUR_CLASS","ArrayFixture"), \
             patch.object(TRANS,"_CUR_VARTYPES",{"root":"ArrayFixture"}), \
             patch.object(TRANS,"COROUTINE_FUNCS",{"Run"}), \
             patch.dict(TRANS.CLASS_CPP_FIELDS,{"ArrayFixture":{"workers":"GdArray<Worker*>"},"Worker":{},"Plain":{}}), \
             patch.dict(TRANS.CLASS_ALL_METHODS,{"ArrayFixture":set(),"Worker":{"Run"},"Plain":{"Run"}}), \
             patch.dict(TRANS.CLASS_COROUTINES,{"Worker":{"Run"},"Plain":set()}):
            for index in ("i","indices[other->index]"):
                result=TRANS.translate_line("root->workers["+index+"]->Run()")
                self.assertTrue(result.startswith("co::detach("),result)
            TRANS.CLASS_CPP_FIELDS["ArrayFixture"]={"workers":"GdArray<Plain*>"}
            result=TRANS.translate_line("root->workers[i]->Run()")
            self.assertNotIn("co::detach",result)

    def types(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "Fixture.gd"
            path.write_text(source)
            return {v.name: v.cpp_type for v in TRANS.parse_file(path).vars}

    def test_dynamic_elapsed_keeps_fractional_frames(self):
        self.assertEqual(self.types('''extends Node
var elapsed = 0
func _process(delta):
    elapsed += delta
''')["elapsed"], "float")

    def test_indirect_clock_and_transitive_assignment(self):
        types = self.types('''extends Node
var elapsed = 0
var total = 0
func step():
    total = elapsed
    self.elapsed += get_process_delta_time()
''')
        self.assertEqual(types["elapsed"], "float")
        self.assertEqual(types["total"], "float")

    def test_explicit_integer_and_discrete_counters_are_preserved(self):
        types = self.types('''extends Node
var count = 0
var quantized: int = 0
func _process(delta):
    count += 1
    quantized += delta
''')
        self.assertEqual(types["count"], "int")
        self.assertEqual(types["quantized"], "int")

    def test_other_objects_and_strings_do_not_promote_a_member(self):
        self.assertEqual(self.types('''extends Node
var count = 0
func _process(delta):
    other.count += delta
    print("count += 0.25")
    # count += delta
''')["count"], "int")

    def test_real_camera_and_signature_accumulators(self):
        for name in ("CameraManager", "SignatureButtonBranch", "HandManager",
                     "ItemManager", "SpeakerController", "TimeScaleManager"):
            cls = TRANS.parse_file(ROOT / "scripts" / (name + ".gd"))
            elapsed = next(v for v in cls.vars if v.name == "elapsed")
            self.assertEqual(elapsed.cpp_type, "float", name)

    def test_clock_uses_actual_delta_slow_motion_and_pause(self):
        compiler = shutil.which("clang++") or shutil.which("c++")
        self.assertIsNotNone(compiler, "A host C++ compiler is required")
        source = r'''
#include "core/frame_clock.h"
#include "core/random_range.h"
#include <cassert>
#include <cmath>
#include <climits>
int main() {
    float elapsed = 0;
    for (int i = 0; i < 30; ++i) {
        frame_clock::begin(1.0f / 30.0f);
        elapsed += frame_clock::process_delta;
    }
    assert(std::abs(elapsed - 1.0f) < 0.00001f);
    frame_clock::begin(0.05f, 0.2f);
    assert(std::abs(frame_clock::process_delta - 0.01f) < 0.00001f);
    assert(std::abs(frame_clock::real_delta - 0.05f) < 0.00001f);
    frame_clock::begin(0.05f, 1.0f, true);
    assert(frame_clock::process_delta == 0);
    frame_clock::begin(-1.0f);
    assert(frame_clock::process_delta == 0);
    int heads = 0;
    for (int i = 0; i < 10000; ++i) {
        const int coin = gd_randi_range(0, 1);
        assert(coin == 0 || coin == 1);
        heads += coin;
        const int signed_range = gd_randi_range(-7, 3);
        assert(signed_range >= -7 && signed_range <= 3);
        assert(gd_randi_range(5, 5) == 5);
        const int reverse = gd_randi_range(6, 2);
        assert(reverse >= 2 && reverse <= 6);
        (void)gd_randi_range(INT_MIN, INT_MAX);
    }
    assert(heads > 4000 && heads < 6000);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp, exe = Path(tmp) / "clock.cpp", Path(tmp) / "clock"
            cpp.write_text(source)
            subprocess.run([compiler, "-std=c++20", "-fsanitize=undefined", "-I", str(ROOT / "ports/wiiu/src"),
                            str(cpp), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)



class ResourceInferenceSemantics(unittest.TestCase):
    def test_speaker_array_exports_bind_live_audio_handles(self):
        spec=importlib.util.spec_from_file_location("openbr_factory", ROOT/"tools/wiiu_port/gen_manager_factory.py")
        factory=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(factory)
        code='\n'.join(factory.export_bindings("m_p__music_manager","MP_MusicManager"))
        self.assertIn('b.speakerArray("speakers_to_stop_after_final_death_3d")',code)
        self.assertIn('speakers_to_stop_after_final_death_3d.push_back(handle)',code)

    def test_dynamic_button_aliases_share_node_storage(self):
        for field in ("alias", "alias_right_click", "alias_scroll_up", "alias_scroll_down"):
            declaration = TRANS.member_declaration("std::string", field, '\"\"')
            self.assertIn(f"std::string& {field}", declaration)
            self.assertIn(f"Node::{field}", declaration)

    def test_pointer_ray_boundary_survives_regeneration(self):
        cls = TRANS.parse_file(ROOT / "scripts/MouseRaycast.gd")
        code = TRANS.generate_impl(cls, "mouse_raycast.h")
        self.assertIn("if (OpenBRGlobal.pointer_controls)", code)
        self.assertIn("controller_overriding = false; return;", code)


    def test_music_branch_selection_retains_audio_resource_pointer(self):
        cls=TRANS.parse_file(ROOT / "scripts/MusicManager.gd")
        fn=next(fn for fn in cls.funcs if fn.name=="LoadTrack")
        old_array=TRANS.CLASS_ARRAY_ELEM.get("MusicManager")
        old_fields=TRANS.CLASS_CPP_FIELDS.get("TrackInstance")
        try:
            TRANS.CLASS_ARRAY_ELEM["MusicManager"]={"trackArray":"TrackInstance"}
            TRANS.CLASS_CPP_FIELDS["TrackInstance"]={"audiofile":"AudioStream*", "audiofile_secondloop":"AudioStream*"}
            self.assertEqual(TRANS._infer_local_types(fn,"MusicManager")["currentTrack"],"AudioStream*")
        finally:
            if old_array is None: TRANS.CLASS_ARRAY_ELEM.pop("MusicManager",None)
            else: TRANS.CLASS_ARRAY_ELEM["MusicManager"]=old_array
            if old_fields is None: TRANS.CLASS_CPP_FIELDS.pop("TrackInstance",None)
            else: TRANS.CLASS_CPP_FIELDS["TrackInstance"]=old_fields

    def test_dealer_grid_keeps_node_references(self):
        item=TRANS.parse_file(ROOT / "scripts/ItemManager.gd")
        pickup=TRANS.parse_file(ROOT / "scripts/PickupIndicator.gd")
        self.assertEqual(next(v.cpp_type for v in item.vars if v.name=="gridParentArray_enemy_available"),"GdArray<Node*>")
        self.assertEqual(next(v.cpp_type for v in pickup.vars if v.name=="dealerGridName"),"Node*")

    def test_speaker_node_assignment_resolves_an_audio_handle(self):
        old_class=TRANS._CUR_CLASS
        old_fields=TRANS.CLASS_CPP_FIELDS.get("SpeakerFixture")
        try:
            TRANS._CUR_CLASS="SpeakerFixture"
            TRANS.CLASS_CPP_FIELDS["SpeakerFixture"]={"speaker":"AudioChannelHandle"}
            for source in ["speaker = self.get_parent()", "speaker = get_parent().get_child(1)"]:
                translated=TRANS.translate_line(source)
                self.assertIn("gd_get_speaker(",translated)
                self.assertIn("nodePathFor",translated)
        finally:
            TRANS._CUR_CLASS=old_class
            if old_fields is None: TRANS.CLASS_CPP_FIELDS.pop("SpeakerFixture",None)
            else: TRANS.CLASS_CPP_FIELDS["SpeakerFixture"]=old_fields

    def test_typed_script_lookup_uses_checked_script_cast(self):
        old_class=TRANS._CUR_CLASS
        old_fields=TRANS.CLASS_CPP_FIELDS.get("LookupFixture")
        try:
            TRANS._CUR_CLASS="LookupFixture"
            TRANS.CLASS_CPP_FIELDS["LookupFixture"]={"target":"LookupFixture*"}
            for source in ('target = get_node("../target")','target = parent.get_child(1)',
                           'target = isFound','target = children[i]', 'if (ready): target = isFound'):
                result=TRANS.translate_line(source)
                self.assertIn("gd_script_cast<LookupFixture>",result)
        finally:
            TRANS._CUR_CLASS=old_class
            if old_fields is None: TRANS.CLASS_CPP_FIELDS.pop("LookupFixture",None)
            else: TRANS.CLASS_CPP_FIELDS["LookupFixture"]=old_fields

    def test_real_interaction_selection_resolves_specialized_host(self):
        # Dealer target is a StaticBody3D with an attached script. The source
        # discovers it via get_children(), so resolving only get_node() is too
        # narrow: the subsequent assignment must resolve isFound as well.
        source=(ROOT/"scripts/InteractionManager.gd").read_text()
        self.assertIn("activeInteractionBranch = isFound", source)
        generated=(ROOT/"ports/wiiu/src/generated/interaction_manager.cpp").read_text()
        self.assertIn("activeInteractionBranch = gd_script_cast<InteractionBranch>(gd_node(isFound))",generated)
        self.assertNotIn("\n\t\tactiveInteractionBranch = isFound;",generated)

    def test_control_position_uses_runtime_transform(self):
        self.assertEqual(TRANS.translate_line('text.position = Vector2(randx, randy)'),
                         'gd_node(text)->setLocalPosition(Vector3(randx, randy, 0));')

    def test_translation_server_updates_the_live_catalog(self):
        self.assertEqual(TRANS.translate_line('TranslationServer.set_locale(setting_language)'),
                         'gd_set_locale(setting_language);')
        self.assertEqual(TRANS.translate_expr('TranslationServer.get_locale()'), 'gd_get_locale()')

    def test_queue_free_keeps_its_receiver(self):
        self.assertEqual(TRANS.translate_line("queue_free()"),"this->queueFree();")
        for receiver in ("obj","self","children[i]"):
            result=TRANS.translate_line(receiver+".queue_free()")
            self.assertIn("->queueFree()",result)
            self.assertNotIn("->this->",result)

    def test_local_origin_assignment_preserves_basis(self):
        for receiver in ("parent", "buttons[i]", "self"):
            result=TRANS.translate_line(receiver+".transform.origin = Vector3(1, 2, 3)")
            self.assertIn("->setLocalPosition(",result)
            self.assertNotIn("->position =",result)
        inline=TRANS.translate_line("if (ready): parent.transform.origin = Vector3(1, 2, 3)")
        self.assertTrue(inline.startswith("if ("))
        self.assertIn("setLocalPosition",inline)
        self.assertNotIn("gd_node(if",inline)

    def test_global_transform_assignment_uses_setter(self):
        self.assertIn("setGlobalTransform(original)", TRANS.translate_line("obj.global_transform = original"))


class FileDictionarySemantics(unittest.TestCase):
    def test_member_loaded_from_file_keeps_dictionary_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"Fixture.gd"
            source.write_text("extends Node\nvar data\nvar total = 0\nfunc Load(file):\n\tdata = file.get_var()\nfunc Read():\n\ttotal = data.total_cash\n")
            result=TRANS.generate_impl(TRANS.parse_file(source),"fixture.h")
            self.assertIn('data["total_cash"]',result)
            self.assertNotIn('data->total_cash',result)

class NullReceiverSemantics(unittest.TestCase):
    def test_typed_null_instance_constant_does_not_dereference(self):
        before=TRANS._CUR_CLASS,TRANS._CUR_VARTYPES,TRANS._CUR_LOCAL_TYPES
        TRANS._CUR_CLASS="ConstantConsumer"; TRANS._CUR_VARTYPES={"save":"ConstStore"}; TRANS._CUR_LOCAL_TYPES={}
        TRANS.CLASS_CONSTANTS["ConstStore"]={"savePath_stats"}
        TRANS.CLASS_CPP_FIELDS["ConstantConsumer"]={"save":"ConstStore*"}
        try:
            result="\n".join(TRANS.translate_body(["\tvar path = save.savePath_stats"]))
            self.assertIn("ConstStore::savePath_stats",result)
            self.assertNotIn("if (!save)",result)
            self.assertIn("save->missing",TRANS.translate_expr("save.missing"))
        finally:
            TRANS._CUR_CLASS,TRANS._CUR_VARTYPES,TRANS._CUR_LOCAL_TYPES=before
            del TRANS.CLASS_CONSTANTS["ConstStore"]; del TRANS.CLASS_CPP_FIELDS["ConstantConsumer"]

    def test_null_receiver_aborts_function_and_callback_keeps_plain_return(self):
        previous = TRANS._CUR_CLASS, TRANS._CUR_LOCAL_TYPES
        TRANS._CUR_CLASS = "NullReceiverFixture"
        TRANS._CUR_LOCAL_TYPES = {}
        TRANS.CLASS_CPP_FIELDS["NullReceiverFixture"] = {"mp": "MP*", "manager": "Manager*"}
        try:
            direct = "\n".join(TRANS.translate_body(["\tmp.health = 1", "\twork()"], is_coroutine=True))
            self.assertIn('if (!mp)', direct)
            self.assertIn('co_return;', direct)
            callback = "\n".join(TRANS.translate_body([
                "\tmp.updated.connect(func(health):", "\t\tmanager.health = health", "\t)"],
                is_coroutine=True))
            body = callback[callback.index('[=]'):]
            self.assertIn('if (!manager)', body)
            self.assertIn('return;', body)
            self.assertNotIn('co_return', body)
            guarded = "\n".join(TRANS.translate_body(["\tif mp and mp.health: work()"], is_coroutine=True))
            self.assertNotIn('if (!mp)', guarded)
        finally:
            TRANS._CUR_CLASS, TRANS._CUR_LOCAL_TYPES = previous
            del TRANS.CLASS_CPP_FIELDS["NullReceiverFixture"]

class ReviewRegressions(unittest.TestCase):
    def test_r4_node_pointer_overrides_survive_transpilation(self):
        hand_cls = TRANS.parse_file(ROOT / "scripts/HandManager.gd")
        hand_hdr = TRANS.generate_header(hand_cls)
        self.assertIn("Node* activeHandParent = nullptr", hand_hdr)
        self.assertNotIn("Variant activeHandParent", hand_hdr)

        dot_cls = TRANS.parse_file(ROOT / "scripts/DotRemover.gd")
        dot_hdr = TRANS.generate_header(dot_cls)
        self.assertIn("Node* p = nullptr", dot_hdr)
        self.assertNotIn("Variant p", dot_hdr)

    def test_r5_postprocess_generator_reflects_source_shader_edits(self):
        import json
        spec = importlib.util.spec_from_file_location(
            "openbr_postprocess", ROOT / "tools/wiiu_port/build_source_postprocess.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            (tmp_root / "main player").mkdir(parents=True)
            (tmp_root / "ports/wiiu/src/gfx").mkdir(parents=True)
            (tmp_root / "tools/wiiu_port/build").mkdir(parents=True)
            shutil.copy2(ROOT / "main player/vignette.gdshader", tmp_root / "main player/vignette.gdshader")
            shutil.copy2(ROOT / "main player/posterization test.gdshader", tmp_root / "main player/posterization test.gdshader")

            baseline = mod.generate(tmp_root)
            report_orig = json.loads((tmp_root / "tools/wiiu_port/build/source_postprocess.json").read_text())
            self.assertEqual(report_orig["vignette_mode"], "hoisted_verified")
            self.assertEqual(report_orig["posterization_mode"], "hoisted_verified")

            post_path = tmp_root / "main player/posterization test.gdshader"
            post_src = post_path.read_text()
            self.assertIn("floor(", post_src)
            post_path.write_text(post_src.replace("floor(", "ceil(", 1))

            modified = mod.generate(tmp_root)
            report_mod = json.loads((tmp_root / "tools/wiiu_port/build/source_postprocess.json").read_text())
            self.assertEqual(report_mod["posterization_mode"], "translated_source")
            self.assertNotEqual(baseline["kRuntimePostNoCasPixelShader"], modified["kRuntimePostNoCasPixelShader"])
            self.assertIn("ceil(", modified["kRuntimePostNoCasPixelShader"])

    def test_r7_health_counter_postfix_preserves_sp_clear_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            gen = Path(tmp) / "generated"
            shutil.copytree(ROOT / "ports/wiiu/src/generated", gen)
            # Re-transpile HandManager, DotRemover, and HealthCounter into the temp copy
            # and run the real postfix_generated.sh end-to-end (covers both R4 and R7).
            subprocess.run(
                [sys.executable, str(ROOT / "tools/wiiu_port/gd_to_cpp_transpiler.py"),
                 "--batch", str(ROOT / "scripts"),
                 "--only", "HandManager", "DotRemover", "HealthCounter",
                 "--outdir", str(gen)],
                cwd=ROOT, check=True, capture_output=True,
            )
            env = {**__import__("os").environ, "OPENBR_GENERATED_DIR": str(gen), "OPENBR_PYTHON": sys.executable}
            subprocess.run(["bash", str(ROOT / "tools/wiiu_port/postfix_generated.sh")],
                           cwd=ROOT, env=env, check=True, capture_output=True)
            self.assertIn("Node* activeHandParent = nullptr", (gen / "hand_manager.h").read_text())
            self.assertIn("Node* p = nullptr", (gen / "dot_remover.h").read_text())
            cpp = (gen / "health_counter.cpp").read_text()
            init_start = cpp.index("void HealthCounter::init()")
            init_end = cpp.index("\n}\n", init_start) + 3
            init_body = cpp[init_start:init_end]
            self.assertIn("if (mp) { mp->health_counter = self; }", init_body)
            self.assertNotIn("HealthCounter: null mp", init_body)
            self.assertIn("ClearDisplay();", init_body)


if __name__ == "__main__":
    unittest.main()
