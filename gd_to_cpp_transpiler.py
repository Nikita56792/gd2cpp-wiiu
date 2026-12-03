#!/usr/bin/env python3
"""
GDScript → C++ Transpiler for OpenBR Wii U Port
=================================================
Lowers GDScript functions and scene-facing calls to the Wii U runtime.
Strict mode reports unsupported constructs before publishing generated files.

Usage:
    python gd_to_cpp_transpiler.py --input scripts/MusicManager.gd \\
                                   --outdir ports/wiiu/src/gameplay/
    # generates: ports/wiiu/src/gameplay/music_manager.h
    #            ports/wiiu/src/gameplay/music_manager.cpp

Batch mode:
    python gd_to_cpp_transpiler.py --batch scripts/ --outdir ports/wiiu/src/gameplay/
"""

from __future__ import annotations

import argparse
import os
import subprocess
import re
import sys
import tempfile
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

# ─── Godot type → C++ type mapping ──────────────────────────────────────────
GODOT_TYPE_MAP: dict[str, str] = {
    "int":                  "int",
    "float":                "float",
    "bool":                 "bool",
    "String":               "std::string",
    "StringName":           "std::string",
    "Vector2":              "Vec2",
    "Vector3":              "Vec3",
    "Color":                "Color",
    "Quaternion":           "Quaternion",
    "Transform3D":          "Mat4",
    "Basis":                "Mat4",
    "Variant":              "Variant",
    "void":                 "void",
    "Node":                 "Node*",
    "Node3D":               "Node*",
    "Node2D":               "Node*",
    "Control":              "Node*",
    "WorldEnvironment":     "Node*",
    "Label":                "Node*",
    "Button":               "Node*",
    "MeshInstance3D":       "Node*",
    "GeometryInstance3D":   "Node*",
    "VisualInstance3D":     "Node*",
    "Sprite3D":             "Node*",
    "Sprite2D":             "Node*",
    "Camera3D":             "Node*",
    "Label3D":              "Node*",
    "Area3D":               "Node*",
    "StaticBody3D":         "Node*",
    "CollisionShape3D":     "Node*",
    "OmniLight3D":          "Node*",
    "DirectionalLight3D":   "Node*",
    "GPUParticles3D":       "Node*",
    "CPUParticles3D":       "Node*",
    "TextureRect":          "Node*",
    "ColorRect":            "Node*",
    "AnimationPlayer":      "AnimationPlayerRef*",
    "FileAccess":           "std::shared_ptr<FileAccess>",
    "DirAccess":            "std::shared_ptr<DirAccess>",
    "AudioEffectLowPassFilter": "AudioLowPassEffect*",
    "AudioStreamPlayer":    "AudioChannelHandle",
    "AudioStreamPlayer2D":  "AudioChannelHandle",
    "AudioStreamPlayer3D":  "AudioChannelHandle",
    "AudioStream":          "AudioStream*",
    "AudioStreamWAV":       "AudioStream*",
    "Signal":               "GodotSignal*",
    "StandardMaterial3D":   "StandardMaterial3D*",
    "ShaderMaterial":       "StandardMaterial3D*",
    "BaseMaterial3D":       "StandardMaterial3D*",
    "Material":             "StandardMaterial3D*",
    "OmniLight3D":          "Node*",
    "SpotLight3D":          "Node*",
    "DirectionalLight3D":   "Node*",
    "Camera3D":             "Node*",
    "Skeleton3D":           "Node*",
    "CollisionShape3D":     "Node*",
    "RigidBody3D":          "Node*",
    "Area3D":               "Node*",
    "Timer":                "TimerHandle",
    "Tween":                "TweenHandle",
    "Array":                "GdArray<Variant>",
    "Dictionary":           "GdDict",
    "PackedByteArray":      "PackedByteArray",
    "PackedStringArray":    "std::vector<std::string>",
    "PackedFloat32Array":   "std::vector<float>",
    "PackedVector3Array":   "std::vector<Vec3>",
    "Texture2D":            "void*",
}

# Generic array pattern: Array[X]
ARRAY_TYPE_RE = re.compile(r"^Array\[(.+)\]$")
STRING_LITERAL_RE = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')

# ─── Godot API → Wii U runtime API mapping ──────────────────────────────────
# Each entry: (godot_pattern_regex, cpp_replacement_template)
# Templates can reference group captures: {0} = full match, {1} = first group, etc.
GODOT_API_MAP: list[tuple[str, str]] = [
    # Node visibility
    (r"(\w+)\.visible\s*=\s*true",   r"\1->visible = true"),
    (r"(\w+)\.visible\s*=\s*false",  r"\1->visible = false"),
    (r"(\w+)\.hide\(\)",             r"\1->visible = false"),
    (r"(\w+)\.show\(\)",             r"\1->visible = true"),

    # Node path lookups: $"path" or $path. translate_expr masks string literals
    # before this map runs, so a quoted $"…" path arrives as $__STR_LITERAL_N__ —
    # match that placeholder first (kept, restored to the quoted path) so it isn't
    # mis-grabbed by the bare `$\w+` rule. Routes through gd_get_node (g_scene's
    # SceneManager is only forward-declared in generated TUs).
    (r'\$\s*(__STR_LITERAL_\d+__)',  r'this->getNode(\1)'),
    (r'\$"([^"]+)"',                 r'this->getNode("\1")'),
    (r'\$([\w/]+)',                     r'this->getNode("\1")'),

    # get_node — translate_expr masks string literals before this map runs, so a
    # string-literal path arrives as __STR_LITERAL_N__; a bare get_node(...) then
    # resolves to Node::get_node (this->get_node), which is complete in every TU
    # (g_scene's SceneManager is only forward-declared here). Receiver-qualified
    # `recv.get_node(...)` likewise maps via the `.`→`->` member pass.
    (r'get_node\(NodePath\((__STR_LITERAL_\d+__)\)\)', r'get_node(\1)'),

    # AudioStreamPlayer speakers are conventionally named `speaker_*`; their
    # .stop() stops the speaker's sound (mapped before the generic .stop()).
    # The receiver may be a chain incl. index (e.g. fireArray[i].speaker.stop()).
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*speaker\w*)\.stop\(\)", r"g_audio->stopSpeaker(\1)"),

    # AnimationPlayer.play / stop / pause
    (r"(\w+)\.play\(\"([^\"]+)\"\)", r"\1->play(\"\2\")"),
    (r"(\w+)\.stop\(\)",             r"\1->stop()"),
    (r"(\w+)\.pause\(\)",            r"\1->pause()"),
    (r"(\w+)\.is_playing\(\)",       r"\1->isPlaying()"),

    # AudioStreamPlayer: map to AudioEngine calls. The speaker may be reached
    # through a receiver chain (e.g. dialogue.speaker_typing.play()), so capture
    # the whole chain as the channel/speaker argument; g_audio is the global.
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*\w+)\.play\(\)",             r"g_audio->playChannel(\1)"),
    # `RCV` matches a receiver chain that may include array index / calls, so
    # `fireArray[i].speaker.pitch_scale` captures the whole `fireArray[i].speaker`.
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*\w+)\.volume_db\s*=\s*(.*)", r"g_audio->setVolume(\1, \2)"),
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*\w+)\.pitch_scale\s*=\s*(.*)", r"g_audio->setPitch(\1, \2)"),
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*\w+)\.stream\s*=\s*(.*)",    r"g_audio->setStream(\1, \2)"),
    # Speaker property READS (the assignment forms above ran first). A speaker is an
    # AudioChannelHandle (int), so `x = speaker.volume_db` must go through g_audio.
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*speaker\w*)\.volume_db",     r"g_audio->getVolume(\1)"),
    (r"((?:\w+(?:\[[^\][]*\]|\([^()]*\))*\.)*speaker\w*)\.pitch_scale",   r"g_audio->getPitch(\1)"),

    # Timer. Always appears as `await <tree>.create_timer(t[, false]).timeout`,
    # where <tree> is get_tree(), OpenBRGlobal.fetch_tree(), or the local `tree`
    # var the transpiler emits. Consume the whole receiver+call and map the
    # awaitable to co::wait(t); the await handler makes it `co_await co::wait(t)`.
    (r"(?:get_tree\(\)|OpenBRGlobal\.fetch_tree\(\)|\btree)"
     r"\.create_timer\(((?:[^,()]|\([^()]*\))+)(?:,[^\)]*)?\)\.timeout",
                                     r"co::wait(\1)"),
    # OpenBRGlobal.sleep(t) is an awaited time-wait coroutine → co::wait(t).
    (r"OpenBRGlobal\.sleep\(((?:[^,()]|\([^()]*\))+)\)", r"co::wait(\1)"),

    # Tree / scene
    (r"get_tree\(\)\.quit\(\)",      r"g_app->quit()"),
    (r"get_tree\(\)\.paused\s*=(?!=)\s*(.*)", r"g_app->setPaused(\1)"),
    (r"get_tree\(\)\.paused\b", r"g_app->isPaused()"),
    (r"get_tree\(\)\.reload_current_scene\(\)", r"g_app->reloadScene()"),
    (r"get_tree\(\)\.change_scene_to_file\(([^\)]+)\)", r"g_app->reloadScene(\1)"),

    # Node.new() → new Node()
    (r"(\w+)\.new\(\)",             r"new \1()"),

    # Node parents/children
    (r"\.get_parent\(\)",            r"->parent"),
    (r"(?<!\.)\bget_parent\(\)",     r"this->parent"),
    (r"(\w+)\.get_children\(\)",     r"\1->getChildrenArray()"),
    (r"get_children\(\)",            r"getChildrenArray()"),
    (r"(?<!\.)\badd_child\(([^\)]+)\)", r"this->addChild(\1)"),
    (r"\.add_child\(",                  r".addChild("),
    (r"(?<![\w.>])queue_free\(\)", r"this->queueFree()"),
    (r"\bqueue_free\(\)", r"queueFree()"),

    # Transform
    (r"\b(\w+)\.global_transform\.basis\s*=\s*\1\.global_transform\.basis\.rotated\(\s*Vector3\.UP\s*,\s*([^)]+)\)", r"\1->rotate_y(\2)"),
    (r"(\w+)\.scale\s*=(?!=)\s*Vector2\(([^)]+)\)", r"\1->scale = Vec3{\2, 1.0f}"),
    (r"global_position",             r"globalPosition()"),
    (r"global_transform",            r"globalTransform()"),
    (r"(\w+)\.position\s*=\s*(.*)", r"\1->position = \2"),
    (r"(\w+)\.rotation\s*=\s*(.*)", r"\1->rotation = \2"),
    (r"(\w+)\.scale\s*=\s*(.*)",    r"\1->scale = \2"),

    # Engine time_scale
    (r"Engine\.time_scale\s*=\s*(.*)", r"g_app->setTimeScale(\1)"),
    (r"Engine\.time_scale",           r"g_app->getTimeScale()"),

    (r"\bAudioServer\.get_bus_volume_db\s*\(", r"g_audio->getBusVolumeDb("),
    (r"\bAudioServer\.set_bus_volume_db\s*\(", r"g_audio->setBusVolumeDb("),
    (r"\bAudioServer\.set_bus_mute\s*\(", r"g_audio->setBusMute("),
    (r"\bAudioServer\.is_bus_mute\s*\(", r"g_audio->isBusMuted("),
    (r"\bAudioServer\.get_bus_count\s*\(", r"g_audio->getBusCount("),
    (r"\bAudioServer\.get_property_list\s*\(", r"audio_server_properties::get("),
    (r"\bProjectSettings\.get_setting\s*\(", r"ProjectSettings::get_setting("),
    (r"\bAudioServer\.get_bus_index\s*\(", r"g_audio->getBusIndex("),
    (r"\bAudioServer\.get_bus_effect\s*\(", r"g_audio->getBusEffect("),
    (r"AudioServer\.[a-z_]+\([^\)]*\)", r"Variant{}"),

    # FileAccess — handled by the generic `FileAccess.` → `FileAccess::` rule below
    # The runtime implements Godot FileAccess path and data operations.

    # TranslationServer uses the same source catalogs as menu/settings.
    (r"TranslationServer\.set_locale\(([^\)]+)\)", r"gd_set_locale(\1)"),
    (r"TranslationServer\.get_locale\([^\)]*\)",    r"gd_get_locale()"),
    (r"TranslationServer\.[a-z_]+\([^\)]*\)",       r"gd_get_locale()"),

    # Input (map to g_input stubs)
    (r"Input\.is_action_pressed\(([^\)]+)\)",   r"g_input->isActionPressed(\1)"),
    (r"Input\.is_action_just_pressed\(([^\)]+)\)", r"g_input->isActionJustPressed(\1)"),
    (r"Input\.is_key_pressed\(([^\)]+)\)",       r"g_input->isKeyPressed(\1)"),
    (r"Input\.get_action_strength\(([^\)]+)\)",  r"g_input->getActionStrength(\1)"),

    # db_to_linear / linear_to_db
    (r"\bdb_to_linear\(",  r"godot::dbToLinear("),
    (r"\blinear_to_db\(",  r"godot::linearToDb("),

    # GDScript math/utility builtins
    (r"\babs\(",                     r"std::abs("),
    (r"\bclamp\(",                   r"gd_clamp("),
    (r"\bmax\(",                     r"std::max("),
    (r"\bmin\(",                     r"std::min("),
    # Godot Control / Vector3 constants
    (r"\bControl\.FOCUS_NONE\b",     r"0"),
    (r"\bControl\.FOCUS_CLICK\b",    r"1"),
    (r"\bControl\.FOCUS_ALL\b",      r"2"),
    (r"\bVector3\.UP\b",             r"Vec3{0.0f, 1.0f, 0.0f}"),
    (r"\bVector3\.DOWN\b",           r"Vec3{0.0f, -1.0f, 0.0f}"),
    (r"\bVector3\.LEFT\b",           r"Vec3{-1.0f, 0.0f, 0.0f}"),
    (r"\bVector3\.RIGHT\b",          r"Vec3{1.0f, 0.0f, 0.0f}"),
    (r"\bVector3\.FORWARD\b",        r"Vec3{0.0f, 0.0f, -1.0f}"),
    (r"\bVector3\.BACK\b",           r"Vec3{0.0f, 0.0f, 1.0f}"),
    (r"\bVector3\.ZERO\b",           r"Vec3{0.0f, 0.0f, 0.0f}"),
    (r"\bVector3\.ONE\b",            r"Vec3{1.0f, 1.0f, 1.0f}"),
    (r"\bfloor\(",                   r"std::floor("),
    (r"\bceil\(",                    r"std::ceil("),
    (r"\bround\(",                   r"std::round("),
    (r"\bsqrt\(",                    r"std::sqrt("),
    (r"\bpow\(",                     r"std::pow("),
    (r"\bsin\(",                     r"std::sin("),
    (r"\bcos\(",                     r"std::cos("),
    (r"\btan\(",                     r"std::tan("),
    (r"\batan2\(",                   r"std::atan2("),
    (r"\bdeg_to_rad\(",              r"degToRad("),
    (r"\brad_to_deg\(",              r"radToDeg("),
    (r"\bsnapped\(([^,]+),\s*([^\)]+)\)", r"snapToGrid(\1, \2)"),
    (r"\blerp\(",                    r"gd_lerp("),
    (r"\brandf\(\)",                 r"(float)rand() / RAND_MAX"),
    (r"\brandi\(\)",                 r"rand()"),
    (r"\brandi_range\(", r"gd_randi_range("),
    (r"\brandf_range\(([^,]+),\s*([^\)]+)\)", r"(\1) + ((float)rand() / RAND_MAX) * ((\2) - (\1))"),
    (r"\bstr\(",                     r"gd_str("),
    (r"\bease\(",                    r"gd_ease("),
    # GDScript static call/const `Type.member` → C++ `Type::member` for the engine
    # types (defined in godot_compat.h) whose static factories/constants are used.
    (r"\b(PhysicsRayQueryParameters3D|FileAccess|DirAccess|JSON|Image|ImageTexture)\.", r"\1::"),
    # Godot class enum constants accessed via the class name → bare global const.
    (r"\b(?:Control|Node|Container)\.(MOUSE_FILTER_\w+|SIZE_\w+)", r"\1"),
    (r"\bprint\(",                   r"WHBLogPrintf("),
    (r"\bpush_warning\(",            r"WHBLogPrintf(\"[WARN] \" "),
    (r"\bpush_error\(",              r"WHBLogPrintf(\"[ERROR] \" "),
    (r"\blen\(([^\)]+)\)",           r"\1.size()"),
    (r"\.size\(\)",                  r".size()"),
    (r"\.append\(",                  r".push_back("),
    (r"\.erase\(",                   r".erase("),
    (r"\.clear\(\)",                 r".clear()"),
    (r"\.has\(",                     r".count("),
    (r"\.empty\(\)",                 r".empty()"),
    (r"\.is_empty\(\)",              r".empty()"),
    (r"\.front\(\)",                 r".front()"),
    (r"\.back\(\)",                  r".back()"),
    (r"\.pop_back\(\)",              r".pop_back()"),
    (r"\.pop_front\(\)",             r".pop_front()"),

    # GDScript bool literals (as words)
    (r"\bnull\b",                    r"nullptr"),
    (r"\btrue\b",                    r"true"),
    (r"\bfalse\b",                   r"false"),

    # GDScript logic operators
    (r"\bnot\s+",                    r"!"),
    (r"\band\b",                     r"&&"),
    (r"\bor\b",                      r"||"),

    # String operations
    (r"\.begins_with\(",             r".starts_with("),
    (r"\.ends_with\(",               r".ends_with("),
    (r"\.contains\(",                r".find("),

    # Signals
    # NB: emit_signal(...) resolves to Node::emit_signal (a no-op until wired). Not
    # rewritten here — translate_expr masks the "signal" string before this map, so a
    # rewrite couldn't see the name. Modern `signal.emit(x)` → GodotSignal->emit(x).
    # NB: connect("signal", MethodName) wrapping is done in postfix_generated.sh —
    # emitting a `[this]{…}` lambda here would be mangled by the array-literal pass.
    (r'disconnect\("(\w+)"',         r"// TRANSPILER: disconnect signal \"\1\""),
]

# Pre-compile API patterns
_COMPILED_API = [(re.compile(pat), repl) for pat, repl in GODOT_API_MAP]

# ─── Coroutine registry ──────────────────────────────────────────────────────
# A GDScript method that contains `await` becomes a C++20 coroutine returning
# co::Task. We collect the C++ names of all such methods across ALL files in a
# first pass so a bare (non-awaited) call to one — GDScript fire-and-forget —
# can be wrapped in co::detach(...) so the lazy Task actually starts.
_CHECKED_GENERATION = False
_CUR_SIGNALS: dict[str, int] = {}
COROUTINE_FUNCS: set[str] = set()

# Same data, but resolved per class so a method name that is a coroutine in one
# class and a plain (void) method in another isn't falsely detached. E.g.
# ShellLoader.LoadShells awaits (coroutine) but RoundManager.LoadShells is void.
# CLASS_COROUTINES[cls] = {coroutine method names}; CLASS_ALL_METHODS[cls] = {all};
# CLASS_VAR_TYPES[cls][var] = base class name (from a `SomeClass*` member/param).
CLASS_COROUTINES:  dict[str, set[str]]            = {}
CLASS_ALL_METHODS: dict[str, set[str]]            = {}
CLASS_METHOD_RETURNS: dict[str, dict[str, str]]  = {}
CLASS_VAR_TYPES:   dict[str, dict[str, str]]      = {}
CLASS_CPP_FIELDS: dict[str, dict[str, str]] = {}
CLASS_BASES: dict[str, str] = {}
CLASS_CONSTANTS: dict[str, set[str]] = {}

# For member-based type inference: every generated class's field names, and the
# reverse index field-name → classes that declare it. An untyped var accessed
# with fields unique to one class is typed as that class (resolves dynamic access
# like activeInteractionBranch.interactionAllowed → InteractionBranch*).
CLASS_FIELDS:      dict[str, set[str]]            = {}
MEMBER_TO_CLASSES: dict[str, set[str]]            = {}
# Array members typed `GdArray<Elem*>` → element class, so a `for x in arrayMember`
# loop var resolves to Elem* for the coroutine-detach check.
CLASS_ARRAY_ELEM:  dict[str, dict[str, str]]      = {}
# Member names whose C++ type is std::string. `stringMember = variant` is ambiguous
# in C++ (operator=(char) competes via Variant→int→char), so the RHS is wrapped in
# gd_str() (identity for strings). Global by name — a false hit only adds a harmless
# gd_str() around an already-string value.
STRING_MEMBERS: set[str] = set()

# Context for the class currently being emitted (set in process_file): the class
# name and a {var/param name -> class name} map used to resolve a call receiver.
_CUR_CLASS: str = ""
_CUR_VARTYPES: dict[str, str] = {}

# Filenames (no extension) of every generated class, collected in the first pass.
# Each generated .cpp includes all of them so cross-class derefs (e.g.
# dealerAI->shotgunShooting->roundManager->...) see complete types, not just the
# header's forward declarations.
GENERATED_HEADERS: set[str] = set()

def func_is_coroutine(fn: "FuncDef") -> bool:
    for ln in fn.body_lines:
        s = ln.strip()
        if s.startswith("await ") or s.startswith("await(") or s == "await":
            return True
        # `var x = await ...` / `return await ...`
        if re.search(r"(^|[=(,\s])await[\s(]", s):
            return True
    return False

def func_returns_value(fn: "FuncDef") -> bool:
    """True if the body has a `return <value>` (so an unannotated function must
    not be typed void). Used to give such functions a Variant return type."""
    for ln in fn.body_lines:
        if re.search(r"(?:^|[:;{]\s*|\belse\s+)return\s+\S", ln.strip()):
            return True
    return False

FUNC_RETURN_OVERRIDES: dict[str, str] = {
    "GetSocketProperties": "MP_UserInstanceProperties*",
    "GetFirstUIFocus": "Node*",
    "VerifyPacket": "GdDict",
    "GetMatchResultStatistics": "GdDict",
    "GetDirection": "std::string",
    "_GetBurnerPhone_Shell": "std::string",
    "GetTime": "std::string",
    "GetEnvironmentalEvent": "std::string",
    "GetPropertyInvalidItems": "GdArray<bool>",
    "GetSocketsToBeginItemGrabbingOn": "GdArray<int>",
    "GetSocketArrayToEndItemGrabbingOn": "GdArray<int>",
    "GetSocketInventoriesToClear": "GdArray<int>",
    "GetBurnerPhone_VerbalIndex": "int",
    "GetNextTurn_Socket": "int",
    "GetFirstTurn_Socket": "int",
    "CheckIfShooterEndingTurnAfterShot": "bool",
    "CheckIfEndingTurnAfterItemUse": "bool",
    "CheckIfJammerHasEligibleTargets": "bool",
    "IsPlacingLastItem": "bool",
    "CheckIfAllInventoriesAreFull": "bool",
    "CheckIfPropertyHasItem": "bool",
    "GetLetter": "std::string",
    "GetStealingVariableDictionary": "GdDict",
}

def function_result(fn: "FuncDef") -> str:
    if fn.return_type == "void" and fn.name in FUNC_RETURN_OVERRIDES:
        return FUNC_RETURN_OVERRIDES[fn.name]
    if fn.return_type == "void" and func_returns_value(fn):
        return "Variant"
    return fn.return_type


def generated_return_type(fn: "FuncDef") -> str:
    result = function_result(fn)
    if not func_is_coroutine(fn):
        return result
    if not _CHECKED_GENERATION:
        return "co::Task"
    return "co::CheckedTask" if result == "void" else f"co::CheckedValueTask<{result}>"


# ─── Data structures ─────────────────────────────────────────────────────────

@dataclass
class VarDecl:
    name: str
    gd_type: str
    cpp_type: str
    default: str
    raw_default: str
    is_export: bool
    is_onready: bool
    node_path: str           # set if @onready $"path"
    is_const: bool
    is_static: bool
    comment: str = ""

@dataclass
class Param:
    name: str
    gd_type: str
    cpp_type: str
    default: str = ""

@dataclass
class FuncDef:
    name: str
    params: list[Param]
    return_type: str
    body_lines: list[str]
    is_static: bool = False
    docstring: str = ""

@dataclass
class SignalDef:
    name: str
    params: list[str]

@dataclass
class ClassDef:
    class_name: str
    extends: str
    vars: list[VarDecl] = field(default_factory=list)
    funcs: list[FuncDef] = field(default_factory=list)
    signals: list[SignalDef] = field(default_factory=list)
    constants: list[VarDecl] = field(default_factory=list)
    source_file: str = ""

# ─── Helpers ─────────────────────────────────────────────────────────────────

def _first_top_colon(s: str) -> int:
    """Index of the first `:` at bracket/quote depth 0 — the block colon of an
    inline compound (`if c: for x in y: z`). -1 if none. Avoids matching a colon
    inside (), [], {} or a string literal."""
    depth = 0
    in_str = False
    q = ""
    i = 0
    while i < len(s):
        c = s[i]
        if in_str:
            if c == q and (i == 0 or s[i - 1] != "\\"):
                in_str = False
        elif c in "\"'":
            in_str, q = True, c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == ":" and depth == 0:
            return i
        i += 1
    return -1

def _split_top_commas(s: str) -> list[str]:
    """Split on commas not nested inside (), [], {} or a string literal."""
    parts, depth, cur = [], 0, ""
    in_str = False
    q = ""
    prev = ""
    for ch in s:
        if in_str:
            cur += ch
            if ch == q and prev != "\\":
                in_str = False
        elif ch in "\"'":
            in_str, q = True, ch; cur += ch
        elif ch in "([{":
            depth += 1; cur += ch
        elif ch in ")]}":
            depth -= 1; cur += ch
        elif ch == "," and depth == 0:
            parts.append(cur); cur = ""
        else:
            cur += ch
        prev = ch
    if cur.strip():
        parts.append(cur)
    return parts

def range_loop_header(var: str, raw_iter: str) -> str | None:
    """Lower a counting iterable to a range-based C++ loop."""
    raw = raw_iter.strip()
    m = re.match(r"^range\s*\((.*)\)$", raw)
    if m:
        args = _split_top_commas(m.group(1))
        if not 1 <= len(args) <= 3:
            if _CHECKED_GENERATION:
                raise ValueError("range() expects one to three arguments")
            return None
    # `for x in <int N>` — bare integer literal or a .size()/.length()/.count() call.
    elif re.fullmatch(r"-?\d+", raw) or re.search(r"\.(size|length|count)\s*\(\s*\)$", raw):
        args = [raw]
    else:
        return None

    bounds = [f"static_cast<int>({translate_expr(arg.strip())})" for arg in args]
    if len(bounds) == 1:
        bounds.insert(0, "0")
    if len(bounds) == 2:
        bounds.append("1")
    return f"for (int {var} : GdIntRange{{{', '.join(bounds)}}})"

def strip_inline_comment(s: str) -> str:
    """Remove trailing # comment from a GDScript value string."""
    # Don't strip # inside string literals
    in_str = False
    str_char = ""
    for idx, ch in enumerate(s):
        if not in_str and ch in ('"', "'"):
            in_str = True
            str_char = ch
        elif in_str and ch == str_char:
            in_str = False
        elif not in_str and ch == '#':
            return s[:idx].rstrip()
    return s


def sanitize_default(val: str) -> str:
    """Turn a GDScript default expression into something that can appear in C++ source."""
    if not val:
        return val
    val = strip_inline_comment(val)
    # GDScript single-quoted strings → double-quoted
    val = re.sub(r"'([^']*)'", r'"\1"', val)
    # GDScript array literal [...] → initializer list (best-effort)
    if val.strip().startswith("["):
        return val
    # GDScript dict literal {} alone → {}
    if val.strip() == "{" or val.strip() == "{}":
        val = "{}"
    # Drop unclosed { or [ — these are complex dicts/arrays we can't inline
    if val.endswith("{") or val.endswith("["):
        return "{}"
    return val


def snake_to_camel(name: str) -> str:
    parts = name.split("_")
    return parts[0] + "".join(p.title() for p in parts[1:])

def class_name_to_filename(name: str) -> str:
    """IntroManager → intro_manager"""
    result = re.sub(r"([A-Z])", r"_\1", name).lstrip("_").lower()
    return result

# Some vars are loosely/un-typed in GDScript (relying on dynamic typing) but
# always hold a concrete type. Pin the real type so member access through them
# resolves 1:1 in C++. Keyed by (class_name, var_name) → GDScript type string.
VAR_TYPE_OVERRIDES: dict[tuple[str, str], str] = {
    ("MP_CenterPiece", "dur_current"): "float",
    ("main", "round_batchs"): "Array[RoundBatch]",
    ("main", "mesh_instance_3d_match_fixing"): "class mesh_instance_3d_match_fixing",
    ("main", "match_fixing"): "class mesh_instance_3d_match_fixing",

    ("RoundManager",  "batchArray"):              "Array[RoundBatch]",
    # Untyped vars that actually hold instantiated nodes.
    ("ShellSpawner",  "spawnedShell"):            "Node3D",
    ("ShellSpawner",  "spawnedShellObjectArray"): "Array[Node]",
    # Untyped integer counter (declared bare, set to 0, used as an array index).
    ("ShellSpawner",  "locationIndex"):           "int",
    # Untyped var assigned a node-array element (inference doesn't see `arr[i]`).
    ("HandManager",   "activeInstance"):          "Node3D",
    ("HandManager",   "activeHandParent"):        "Node3D",
    ("DotFix",        "p"):                       "Node",
    # This field stores the actual grid node, despite its misleading source name.
    ("PickupIndicator", "dealerGridName"): "Node3D",
    # Multiplayer untyped arrays / refs holding concrete MP classes
    ("MP_UserInstanceHandler", "instance_property_array"): "Array[MP_UserInstanceProperties]",
    ("MP_UserInstanceHandler", "scene_root"): "Node3D",
    ("MP_InteractionIntermed", "intermed_activeParent"): "Node3D",
    ("MP_InteractionIntermed", "intermed_description"): "MP_DescriptionManager",
    ("MP_InteractionManager", "activeParent"): "Node3D",
    ("MP_InteractionManager", "activeInteractionBranch"): "MP_InteractionBranch",
    ("MP_InteractionManager", "current_hover_parent"): "Node3D",
    ("MP_CenterPiece", "arms_locked_array"): "Array[bool]",
    ("MP_IngameLobbyUI", "segment_array"): "Array[MP_UserInfoSegment]",
    ("MP_IngameLobbyUI", "user_info_segment_array"): "Array[MP_UserInfoSegment]",
    ("MP_UserCameraLook", "mouse_position"): "Vector2",
    ("MP_UserCameraLook", "joystick_position"): "Vector2",
    ("MP_Viewblocker", "color_current"): "Color",
    ("MP_Viewblocker", "color_start"): "Color",
    ("MP_Viewblocker", "color_end"): "Color",
    ("MP_LobbyUI", "pos_lobby_id_console_host"): "Vector3",
    ("MP_LobbyUI", "pos_lobby_id_console_client"): "Vector3",
    ("MP_Jammer", "valid_target_array"): "Array[bool]",
    ("MP_Jammer", "current_target"): "MP_UserInstanceProperties",
    ("MP_Jammer", "screen_active"): "Texture2D",
    ("MP_Jammer", "screen_idle"): "Texture2D",
    ("MP_ItemRemover_Main", "item_lerp_array"): "Array[MP_SeparateLerp]",
}

# Untyped function-local vars whose concrete type is known across MP scripts
LOCAL_TYPE_OVERRIDES: dict[tuple[str, str], str] = {
    ("MP_UserInstanceHandler", "property_to_delete"): "MP_UserInstanceProperties*",
    ("MP_GameStateManager", "alive_user_property_array"): "GdArray<MP_UserInstanceProperties*>",
    ("MP_Jammer", "eligible_property_array"): "GdArray<MP_UserInstanceProperties*>",
    ("MP_Jammer", "screen_active"): "void*",
}

def map_type(gd_type: str) -> str:
    if not gd_type or gd_type == "":
        return "auto"
    # Array[X] → GdArray<X> (GDScript Array semantics: append/erase/has/find…)
    m = ARRAY_TYPE_RE.match(gd_type)
    if m:
        inner = map_type(m.group(1))
        return f"GdArray<{inner}>"
    # Direct mapping
    if gd_type in GODOT_TYPE_MAP:
        return GODOT_TYPE_MAP[gd_type]
    # Unknown custom class - assume pointer
    return f"{gd_type}*"

def infer_cpp_type(gd_type: str, default: str, raw_default: str = "", name: str = "") -> str:
    if gd_type:
        return map_type(gd_type)

    raw = strip_inline_comment((raw_default or "").strip())
    val = (default or "").strip()
    probe = raw or val

    if probe in ("true", "false"):
        return "bool"
    if re.fullmatch(r"-?\d+", probe):
        return "int"
    if re.fullmatch(r"-?(?:\d+\.\d*|\d*\.\d+)", probe):
        return "float"
    if probe.startswith(("\"", "'")):
        return "std::string"
    if probe.startswith("Color("):
        return "Color"

    ctor = re.fullmatch(r"(\w+)\.new\(\)", probe)
    if ctor:
        return f"{ctor.group(1)}*"

    if raw.startswith("["):
        inner = raw[1:]
        if raw.endswith("]"):
            inner = raw[1:-1]
        inner = inner.strip()
        if not inner:
            return "GdArray<Variant>"
        if re.fullmatch(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')(\s*,\s*(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))*""", inner):
            return "GdArray<std::string>"
        if re.fullmatch(r"-?\d+(\s*,\s*-?\d+)*", inner):
            return "GdArray<int>"
        if re.fullmatch(r"-?(?:\d+\.\d*|\d*\.\d+)(\s*,\s*-?(?:\d+\.\d*|\d*\.\d+))*", inner):
            return "GdArray<float>"
        return "GdArray<Variant>"

    if raw.startswith("{"):
        return "GdDict"

    # Untyped, no default: a name containing "array" is almost always a GDScript
    # Array (`var fooArray`), used later as one — type it GdArray<Variant>.
    if name and "array" in name.lower():
        return "GdArray<Variant>"

    return "Variant"

def default_value_for_type(cpp_type: str) -> str:
    # Containers (incl. GdArray<X*>, which contains `*`) default to `{}` — check
    # this BEFORE the pointer case below.
    if ("vector" in cpp_type or "unordered_map" in cpp_type or cpp_type == "GdDict"
            or cpp_type.startswith(("GdArray<", "std::vector"))):
        return "{}"
    if cpp_type in ("int", "AudioChannelHandle", "TimerHandle", "TweenHandle"):
        return "0"
    if cpp_type in ("float", "double"):
        return "0.0f" if cpp_type == "float" else "0.0"
    if cpp_type == "bool":
        return "false"
    if cpp_type == "std::string":
        return '""'
    if "*" in cpp_type:
        return "nullptr"
    return "{}"

def coerce_default(cpp_type: str, translated_default: str) -> str:
    """Fix a translated default that doesn't fit a value type:
      • GDScript `null` → `nullptr` is wrong for non-pointer types (int handles,
        Variant, std::string …) — use the type's zero value instead.
      • A Variant can't be initialised from a Vector*/aggregate in our stub —
        fall back to an empty Variant.
    """
    d = translated_default.strip()
    if d == "nullptr" and "*" not in cpp_type:
        return default_value_for_type(cpp_type)
    if d == "GdDict{}" and cpp_type not in ("GdDict", "Variant"):
        return "{}"
    if cpp_type == "Variant" and re.match(r"^(Vector[234]|Vec[234]|Color)\b", d):
        return "{}"
    return translated_default

def _mask_string_literals(text: str) -> tuple[str, list[str]]:
    literals: list[str] = []

    def repl(match: re.Match[str]) -> str:
        idx = len(literals)
        literals.append(match.group(0))
        return f"__STR_LITERAL_{idx}__"

    return STRING_LITERAL_RE.sub(repl, text), literals

def _restore_string_literals(text: str, literals: list[str]) -> str:
    for idx, literal in enumerate(literals):
        if literal.startswith("'"):
            inner = literal[1:-1]
            inner = inner.replace("\\'", "'").replace("\\", "\\\\").replace('"', '\\"')
            literal = f'"{inner}"'
        text = text.replace(f"__STR_LITERAL_{idx}__", literal)
    return text

def custom_pointer_types(cpp_type: str) -> set[str]:
    types: set[str] = set()
    for match in re.finditer(r"\b([A-Za-z_]\w*)\s*\*", cpp_type):
        candidate = match.group(1)
        if candidate in {
            "void", "char", "int", "float", "double", "bool",
            "Node", "Variant", "Color", "Mat4", "Vec2", "Vec3", "Vec4",
            "Quat", "AudioStream", "AutoplayRuntime", "AnimationPlayerRef",
            "SceneManager", "GodotSignal", "InputEventKey", "InputEvent",
            "Vector2", "Vector3", "Vector4", "PackedByteArray", "PackedInt32Array",
            "PackedFloat32Array", "PackedStringArray", "SceneTree", "ColorRect",
            "ENetMultiplayerPeer", "PackedScene", "AudioChannelHandle",
            "TimerHandle", "TweenHandle",
            "StandardMaterial3D", "Material", "Quaternion",
            "WorldEnvironment", "Environment",
            "InputEventMouseButton", "InputEventMouseMotion",
            "InputEventJoypadButton", "InputEventJoypadMotion",
            # Godot node classes aliased to Node in scene/node.h (don't fwd-declare
            # them as separate classes — that clashes with the `using X = Node`).
            "Node3D", "Node2D", "CanvasItem", "Control", "StaticBody3D",
            "RigidBody3D", "CharacterBody3D", "Area3D", "CollisionShape3D",
            "CollisionObject3D", "MeshInstance3D", "Camera3D", "Label3D",
            "Label", "Sprite3D", "Sprite2D", "Marker3D", "Button",
            "Light3D", "OmniLight3D", "SpotLight3D", "DirectionalLight3D",
            "RichTextLabel", "CanvasLayer", "TextureRect", "GeometryInstance3D",
            "VisualInstance3D", "VBoxContainer", "HBoxContainer", "MarginContainer",
            "ScrollContainer", "PanelContainer", "Image", "ImageTexture", "Curve",
            "ItemList", "TabContainer", "TextEdit", "CheckBox",
        }:
            continue
        types.add(candidate)
    return types

def apply_api_map(line: str) -> str:
    for pat, repl in _COMPILED_API:
        line = pat.sub(repl, line)
    return line

def indent_level(line: str) -> int:
    prefix = line[:len(line) - len(line.lstrip(" \t"))]
    return len(prefix.expandtabs(4)) // 4

def spaces_to_tabs(line: str) -> str:
    """Godot uses tabs; normalise."""
    return line

# ─── Parser ──────────────────────────────────────────────────────────────────

CLASS_RE       = re.compile(r"^class_name\s+(\w+)(?:\s+extends\s+(\w+))?")
EXTENDS_RE     = re.compile(r"^extends\s+(\w+)")
# The type group uses `*` (not `+`) so GDScript's inferred-type shorthand
# `var x := val` / `@export var x: Type = val` both parse (with `:=`, the type
# capture is empty and the value is taken after the `=`).
# Accept all @export variants: @export, @export_multiline, @export_range(0,9),
# @export_enum("a","b"), @export_file, @export_node_path, ... (optional (args)).
EXPORT_VAR_RE  = re.compile(r"^@export(?:_\w+)?(?:\([^)]*\))?\s+var\s+(\w+)\s*(?::\s*([^=\n]*?))?\s*(?:=\s*(.+))?$")
ONREADY_RE     = re.compile(r"^@onready\s+var\s+(\w+)\s*(?::\s*([\w\[\]]+))?\s*:?=\s*(.+)$")
VAR_RE         = re.compile(r"^var\s+(\w+)\s*(?::\s*([^\s=]*))?\s*(?:=\s*(.+))?$")
CONST_RE       = re.compile(r"^const\s+(\w+)\s*(?::\s*([^\s=]*))?\s*=\s*(.+)$")
SIGNAL_RE      = re.compile(r"^signal\s+(\w+)(?:\(([^\)]*)\))?")
FUNC_RE        = re.compile(r"^(static\s+)?func\s+(\w+)\s*\(([^\)]*)\)\s*(?:->\s*(\w+))?\s*:")
PARAM_RE       = re.compile(r"(\w+)\s*(?::\s*([^\s,=]*))?\s*(?:=\s*([^,]+))?")
COMMENT_RE     = re.compile(r"^\s*#")

_CPP_RESERVED_IDS = {"default": "gd_default", "new": "gd_new", "template": "gd_template"}

def sanitize_ident(name: str) -> str:
    return _CPP_RESERVED_IDS.get(name, name)

def parse_params(raw: str) -> list[Param]:
    params = []
    if not raw.strip():
        return params
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        m = PARAM_RE.match(part)
        if m:
            name = sanitize_ident(m.group(1))
            gd_type = (m.group(2) or "").strip()
            default = (m.group(3) or "").strip()
            cpp_type = infer_cpp_type(gd_type, sanitize_default(default), default)
            params.append(Param(name=name, gd_type=gd_type, cpp_type=cpp_type, default=default))
    return params

def parse_onready_path(expr: str) -> str:
    """Extract node path from @onready expressions."""
    expr = expr.strip()
    # $"some/path"
    m = re.match(r'^\$"([^"]+)"', expr)
    if m:
        return m.group(1)
    # $some_name
    m = re.match(r"^\$([\w/]+)", expr)
    if m:
        return m.group(1)
    return ""

def complete_initializer(value: str, lines: list[str], index: int) -> tuple[str, int]:
    masked, _ = _mask_string_literals(value)
    depth = sum(masked.count(c) for c in "[{") - sum(masked.count(c) for c in "]}")
    while depth > 0 and index + 1 < len(lines):
        index += 1
        part = strip_inline_comment(lines[index]).strip()
        masked, _ = _mask_string_literals(part)
        depth += sum(masked.count(c) for c in "[{") - sum(masked.count(c) for c in "]}")
        value += " " + part
    return value, index


def parse_file(path: Path) -> ClassDef:
    cls = ClassDef(class_name="", extends="Node", source_file=str(path))

    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    # Detect class name / extends from file
    for line in lines[:30]:
        line_s = line.strip()
        m = CLASS_RE.match(line_s)
        if m:
            cls.class_name = m.group(1)
            cls.extends = m.group(2) or "Node"
            break
        m = EXTENDS_RE.match(line_s)
        if m:
            cls.extends = m.group(1)

    if not cls.class_name:
        cls.class_name = path.stem  # fallback

    # Second pass: collect members and functions
    i = 0
    while i < len(lines):
        raw = lines[i]
        line_s = raw.strip()

        # Skip blank / pure comment lines at top level
        if not line_s or COMMENT_RE.match(raw):
            i += 1
            continue

        # @export var
        m = EXPORT_VAR_RE.match(line_s)
        if m:
            name = m.group(1)
            gd_type = re.sub(r"\s*#.*$", "", (m.group(2) or "")).strip()  # strip inline comments
            gd_type = VAR_TYPE_OVERRIDES.get((cls.class_name, name), gd_type)
            raw_default = (m.group(3) or "").strip()
            raw_default, i = complete_initializer(raw_default, lines, i)
            default = sanitize_default(raw_default)
            cpp_type = infer_cpp_type(gd_type, default, raw_default, name)
            cls.vars.append(VarDecl(
                name=name, gd_type=gd_type, cpp_type=cpp_type,
                default=default, raw_default=raw_default,
                is_export=True, is_onready=False,
                node_path="", is_const=False, is_static=False,
            ))
            i += 1
            continue

        # @onready var
        m = ONREADY_RE.match(line_s)
        if m:
            name = m.group(1)
            gd_type = VAR_TYPE_OVERRIDES.get((cls.class_name, name), (m.group(2) or "").strip())
            expr = (m.group(3) or "").strip()
            if expr.startswith(("[", "{")):
                parts = [expr]
                def unclosed(value):
                    protected, _ = _mask_string_literals(value)
                    return sum(protected.count(c) for c in "[{") > sum(protected.count(c) for c in "]}")
                while unclosed(" ".join(parts)) and i + 1 < len(lines):
                    i += 1
                    parts.append(strip_inline_comment(lines[i]).strip())
                expr = " ".join(parts)
            node_path = parse_onready_path(expr)
            cpp_type = map_type(gd_type) if gd_type else ("GdArray<Variant>" if expr.startswith("[") and "{" in expr else "GdArray<Node*>" if expr.startswith("[") else "Node*")
            cls.vars.append(VarDecl(
                name=name, gd_type=gd_type, cpp_type=cpp_type,
                default="nullptr", raw_default=expr, is_export=False, is_onready=True,
                node_path=node_path, is_const=False, is_static=False,
            ))
            i += 1
            continue

        # const
        m = CONST_RE.match(line_s)
        if m:
            name = m.group(1)
            gd_type = (m.group(2) or "").strip()
            raw_value = (m.group(3) or "").strip()
            raw_value, i = complete_initializer(raw_value, lines, i)
            value = sanitize_default(raw_value)
            cpp_type = infer_cpp_type(gd_type, value, raw_value)
            cls.constants.append(VarDecl(
                name=name, gd_type=gd_type, cpp_type=cpp_type,
                default=value, raw_default=raw_value, is_export=False, is_onready=False,
                node_path="", is_const=True, is_static=False,
            ))
            i += 1
            continue

        # var
        m = VAR_RE.match(line_s)
        if m:
            name = m.group(1)
            gd_type = (m.group(2) or "").strip()
            gd_type = VAR_TYPE_OVERRIDES.get((cls.class_name, name), gd_type)
            raw_default = (m.group(3) or "").strip()
            raw_default, i = complete_initializer(raw_default, lines, i)
            default = sanitize_default(raw_default)
            cpp_type = infer_cpp_type(gd_type, default, raw_default, name)
            if not default:
                default = default_value_for_type(cpp_type)
            cls.vars.append(VarDecl(
                name=name, gd_type=gd_type, cpp_type=cpp_type,
                default=default, raw_default=raw_default, is_export=False, is_onready=False,
                node_path="", is_const=False, is_static=False,
            ))
            i += 1
            continue

        # signal
        m = SIGNAL_RE.match(line_s)
        if m:
            sig_name = m.group(1)
            sig_params = [p.strip() for p in (m.group(2) or "").split(",") if p.strip()]
            cls.signals.append(SignalDef(name=sig_name, params=sig_params))
            i += 1
            continue

        # func
        m = FUNC_RE.match(line_s)
        if m:
            is_static = bool(m.group(1))
            func_name = m.group(2)
            params_raw = m.group(3)
            ret_type = map_type(m.group(4) or "void")
            params = parse_params(params_raw)

            # Collect body until dedent
            body: list[str] = []
            base_indent = indent_level(raw)
            i += 1
            while i < len(lines):
                bline = lines[i]
                if bline.strip() == "":
                    body.append("")
                    i += 1
                    continue
                blevel = indent_level(bline)
                if blevel <= base_indent and bline.strip():
                    break
                body.append(bline)
                i += 1

            # Godot lifecycle delta is a float (untyped in GDScript → would map to
            # Variant and break arithmetic like `shake_timer -= delta`).
            if func_name in ("_process", "_physics_process") and params:
                params[0].cpp_type = "float"
            # Godot input callbacks take an InputEvent (untyped → Variant would
            # break event.is_action_pressed(...) etc.).
            if func_name in ("_input", "_unhandled_input", "_unhandled_key_input",
                             "_gui_input") and params:
                params[0].cpp_type = "InputEvent*"

            cls.funcs.append(FuncDef(
                name=func_name,
                params=params,
                return_type=ret_type,
                body_lines=body,
                is_static=is_static,
            ))
            continue

        i += 1

    _infer_fractional_members(cls)
    _infer_node_typed_vars(cls)
    return cls


def _infer_fractional_members(cls: ClassDef) -> None:
    """Preserve dynamic numeric promotion of untyped GDScript accumulators.

    An integer initializer does not constrain `var elapsed = 0` to integers in
    GDScript. In C++, inferring int here loses every fractional frame increment.
    Keep explicitly typed integers and integer counters; promote only members
    assigned a fractional expression, propagating through other promoted members.
    """
    candidates = {v.name: v for v in cls.vars
                  if not v.gd_type and not v.is_onready and v.cpp_type == "int"}
    fractional = {v.name for v in cls.vars if v.cpp_type in ("float", "double")}
    assignment = re.compile(r"(?<![\w.])(?:self\.)?(\w+)\s*(?:\+=|-=|\*=|/=|=(?!=))\s*([^;\n]+)")
    float_call = re.compile(r"\b(?:get_(?:physics_)?process_delta_time|randf(?:_range)?|lerpf?|inverse_lerp|move_toward|float)\s*\(")
    decimal = re.compile(r"(?<![\w.])(?:\d+\.\d*|\.\d+)(?![\w.])")
    changed = True
    while changed:
        changed = False
        for fn in cls.funcs:
            floats = fractional | {p.name for p in fn.params
                                   if p.cpp_type in ("float", "double")}
            for raw in fn.body_lines:
                code, _ = _mask_string_literals(strip_inline_comment(raw))
                for match in assignment.finditer(code):
                    name, rhs = match.groups()
                    if name not in candidates or name in fractional:
                        continue
                    identifiers = set(re.findall(r"\b\w+\b", rhs))
                    if float_call.search(rhs) or decimal.search(rhs) or identifiers & floats:
                        candidates[name].cpp_type = "float"
                        fractional.add(name)
                        changed = True

# An untyped GDScript var that holds a Node — directly (assigned instantiate /
# get_node / get_child / get_parent / find_child / $path) or transitively
# (`a = b` where b holds a node) — is typed Node* (not Variant) so node member
# access (->position, ->itemName, …) and add_child/get_children resolve. A var
# also assigned a string/number/array literal is left as Variant (ambiguous).
_NODE_RHS_RE = re.compile(
    r"\.(instantiate|get_node|get_child|get_parent|find_child)\s*\(|"
    r"^(get_node|get_tree)\s*\(|^\$")
_LITERAL_RHS_RE = re.compile(r'^("|\'|-?\d|\[|\{|true\b|false\b)')

# A var you call a Node method on is a Node — even if it was assigned via a path the
# value-inference can't see (e.g. `x = some_array[i]`). Fallback to Node* typing.
def _accesses_node_method(name: str, body: str) -> bool:
    return bool(re.search(
        rf"\b{re.escape(name)}\s*\.\s*"
        r"(get_child|get_children|get_parent|queue_free|add_child|remove_child|"
        r"find_child|get_node|get_child_count)\s*\(", body))
_ASSIGN_RE = re.compile(r"^(?:var\s+)?(\w+)\s*(?::\s*[\w\[\]]+\s*)?=\s*(.+?)\s*$")

def _infer_node_typed_vars(cls: "ClassDef") -> None:
    assigns: list[tuple[str, str]] = []
    for fn in cls.funcs:
        for ln in fn.body_lines:
            am = _ASSIGN_RE.match(ln.strip())
            if am:
                assigns.append((am.group(1), am.group(2)))
    node_names: set[str] = set()
    other_names: set[str] = set()
    for lhs, rhs in assigns:
        if _NODE_RHS_RE.search(rhs):
            node_names.add(lhs)
        elif _LITERAL_RHS_RE.match(rhs):
            other_names.add(lhs)
    # Propagate through plain `a = b` aliases until no new node-typed names appear.
    changed = True
    while changed:
        changed = False
        for lhs, rhs in assigns:
            if re.fullmatch(r"\w+", rhs) and rhs in node_names and lhs not in node_names:
                node_names.add(lhs)
                changed = True
    for v in cls.vars:
        assigned = [strip_inline_comment(rhs).strip() for lhs, rhs in assigns if lhs == v.name]
        if (v.cpp_type == "Variant" and not v.gd_type and assigned
                and any(rhs.startswith("AudioServer.get_bus_effect(") for rhs in assigned)
                and all(rhs == "null" or rhs.startswith("AudioServer.get_bus_effect(") for rhs in assigned)):
            v.cpp_type = "AudioLowPassEffect*"
            v.default = "nullptr"
        if (v.cpp_type == "Variant" and not v.is_export and not v.is_onready
                and v.name in node_names and v.name not in other_names):
            v.cpp_type = "Node*"
            v.default = "nullptr"

    for v in cls.vars:
        if v.cpp_type == "GdArray<Variant>" and not v.gd_type:
            rhs = [value for lhs, value in assigns if lhs == v.name]
            types = {other.cpp_type for value in rhs for other in cls.vars if other.name == value.strip()}
            if len(types) == 1 and next(iter(types)).startswith("GdArray<"):
                v.cpp_type = next(iter(types))
    # Member-based inference: an untyped var accessed with fields that belong to a
    # specific generated class is typed as that class (so e.g.
    # activeInteractionBranch.interactionAllowed resolves to InteractionBranch).
    body_text = "\n".join(ln for fn in cls.funcs for ln in fn.body_lines)
    for v in cls.vars:
        if (v.cpp_type != "Variant" or v.is_export or v.is_onready
                or v.name in other_names):
            continue
        best = _best_class_by_member_access(v.name, body_text, cls.class_name)
        if best:
            v.cpp_type = f"{best}*"
            v.default = "nullptr"
        elif _accesses_node_method(v.name, body_text):
            v.cpp_type = "Node*"
            v.default = "nullptr"

    # Same inference for untyped FUNCTION PARAMETERS (typed per their own body), so
    # both the header decl and the impl signature agree (must run before emit).
    for fn in cls.funcs:
        fbody = "\n".join(fn.body_lines)
        for p in fn.params:
            if p.cpp_type in ("Variant", "auto"):
                best = _best_class_by_member_access(p.name, fbody, cls.class_name)
                if best:
                    p.cpp_type = f"{best}*"

def _best_class_by_member_access(name: str, body: str, self_class: str) -> str | None:
    """Return the generated class whose fields best explain the members accessed on
    `name` in `body` (≥2 class-fields, the class must declare all of them; most
    specific wins), or None. Used to type untyped vars/params/locals 1:1."""
    if not MEMBER_TO_CLASSES:
        return None
    accessed = set(re.findall(rf"\b{re.escape(name)}\s*\.\s*(\w+)", body))
    hit = {m for m in accessed if m in MEMBER_TO_CLASSES}
    if len(hit) < 2:
        return None
    candidates = [c for c, f in CLASS_FIELDS.items() if c != self_class and hit <= f]
    if not candidates:
        return None
    return min(candidates, key=lambda c: len(CLASS_FIELDS[c]))

def _infer_local_types(fn: "FuncDef", self_class: str) -> dict[str, str]:
    """Member-based types for a function's untyped LOCAL vars (`var x = …`). Used at
    impl time (locals don't appear in the header). Skips locals assigned a literal."""
    body = "\n".join(fn.body_lines)
    locals_ = set(re.findall(r"^\s*var\s+(\w+)\b", body, re.M))
    for m in re.finditer(r"(?:^|\n)\s*(?:var\s+)?(\w+)\s*=\s*([^\n]+)", body):
        if _LITERAL_RHS_RE.match(m.group(2).strip()):
            locals_.discard(m.group(1))
    out: dict[str, str] = {m.group(1): map_type(m.group(2)) for m in re.finditer(r"^\s*var\s+(\w+)\s*:\s*(\w+)\s*=", body, re.M)}
    for name in locals_:
        assignments = re.findall(rf"^\s*{re.escape(name)}\s*=\s*(.+)$", body, re.M)
        member_types = set()
        for expression in assignments:
            expression = strip_inline_comment(expression).strip()
            field = re.fullmatch(r"(\w+)(\[[^\]]+\])?\.(\w+)", expression)
            if not field: continue
            receiver, index, member = field.groups()
            owner = (CLASS_ARRAY_ELEM.get(self_class, {}).get(receiver) if index else
                     CLASS_VAR_TYPES.get(self_class, {}).get(receiver))
            if owner:
                kind = CLASS_CPP_FIELDS.get(owner.rstrip("*"), {}).get(member)
                if kind: member_types.add(kind)
        if len(member_types) == 1:
            out[name] = next(iter(member_types))
            continue
        best = _best_class_by_member_access(name, body, self_class)
        if best:
            out[name] = f"{best}*"
        elif _accesses_node_method(name, body):
            out[name] = "Node*"
    return out

# Local-var types for the function currently being emitted (set in generate_impl).
_CUR_LOCAL_TYPES: dict[str, str] = {}

# Names of Dictionary-typed vars in scope (members + the current function's locals).
# GDScript `dict.key` is subscript access — rewritten to `dict["key"]` (a std::map
# has no `.key` member). Set per function in generate_impl.
_CUR_DICT_VARS: set[str] = set()
# Dictionary methods that stay method calls (not subscripts).
_DICT_METHODS = {"size", "keys", "values", "has", "has_all", "get", "erase", "clear",
                 "is_empty", "duplicate", "merge", "hash", "find_key", "count", "empty",
                 "begin", "end"}

# ─── GDScript body → C++ body conversion ────────────────────────────────────

# Statements that open a block and need a matching `}` when indentation drops
BLOCK_OPENERS_RE = re.compile(
    r"^(if\s*\(|else\s*\{|else if\s*\(|for\s*\(|while\s*\(|// TRANSPILER: match)"
)

def _collapse_dict_literals(body_lines: list[str]) -> list[str]:
    """Keep multiline dict/array literals inside their containing statement, and split `for ...: if ...:` headers."""
    out = []
    i = 0
    while i < len(body_lines):
        line = body_lines[i]
        # Split GDScript `for X in Y: if COND:` (with indented body on next line) into two lines
        m_for_if = re.match(r"^(\s*)(for\s+.+?:)\s+(if\s+.+?:)\s*$", strip_inline_comment(line))
        if m_for_if:
            ind = m_for_if.group(1)
            out.append(ind + m_for_if.group(2))
            out.append(ind + "\t" + m_for_if.group(3))
            i += 1
            continue
        masked, _ = _mask_string_literals(strip_inline_comment(line))
        depth = (masked.count("{") - masked.count("}")) + (masked.count("[") - masked.count("]"))
        while depth > 0 and i + 1 < len(body_lines):
            i += 1
            part = strip_inline_comment(body_lines[i]).strip()
            masked, _ = _mask_string_literals(part)
            depth += (masked.count("{") - masked.count("}")) + (masked.count("[") - masked.count("]"))
            line += " " + part
        out.append(line)
        i += 1
    return out


def _dictionary_literals(text: str) -> str:
    result = ""
    i = 0
    while i < len(text):
        if text[i] != "{":
            result += text[i]; i += 1; continue
        end = i + 1
        depth = 1
        while end < len(text) and depth:
            depth += (text[end] == "{") - (text[end] == "}")
            end += 1
        if depth:
            raise ValueError("unclosed dictionary literal")
        inner = text[i+1:end-1]
        if not inner.strip():
            result += "GdDict{}"
            i = end
            continue
        fields = [part for part in _split_top_commas(inner) if part.strip()]
        pairs = []
        for field in fields:
            colon = _first_top_colon(field)
            if colon < 0:
                # GDScript Lua-style dictionary entry: `"key" = value`
                eq = re.match(r"^\s*(__STR_LITERAL_\d+__)\s*=(?!=)(.*)$", field)
                if not eq:
                    break
                key_part = eq.group(1)
                rhs_raw = eq.group(2)
            else:
                key_part = field[:colon]
                rhs_raw = field[colon+1:]
            rhs = _dictionary_literals(rhs_raw).strip()
            if rhs.startswith("[") and rhs.endswith("]"):
                rhs = "Variant::Array{" + rhs[1:-1] + "}"
            pairs.append("{" + key_part + ", " + rhs + "}")
        if fields and len(pairs) == len(fields):
            result += "GdDict{" + ",".join(pairs) + "}"
        else:
            result += "{" + _dictionary_literals(inner) + "}"
        i = end
    return result

def prune_false_branches(lines: list[str]) -> list[str]:
    # Removing dead suspension points before GCC assigns coroutine state IDs
    # avoids a broken resume dispatch observed on PowerPC.
    result = []
    skipped_indent = None
    for raw in lines:
        code = strip_inline_comment(raw).strip()
        depth = indent_level(raw)
        if skipped_indent is not None:
            if not code or depth > skipped_indent:
                continue
            skipped_indent = None
        branch = re.match(r"^(if|elif|while)\b", code)
        colon = _first_top_colon(code) if branch else -1
        if branch and colon >= 0 and unwrap_parentheses(code[branch.end():colon].strip()) == "false":
            indent = raw[:len(raw) - len(raw.lstrip())]
            result.extend((indent + code[:colon + 1], indent + "\tpass"))
            if not code[colon + 1:].strip():
                skipped_indent = depth
        else:
            result.append(raw)
    return result


def translate_body(body_lines: list[str], base_indent: int = 1,
                   is_coroutine: bool = False, result_type: str = "void",
                   parameters: list[Param] | tuple[()] = ()) -> list[str]:
    """
    Translate a GDScript function body to C++.
    Preserves ALL branches, conditions, constants, timings.
    Inserts closing `}` when indentation drops (GDScript indent = C++ block).
    """
    if not body_lines:
        return []
    body_lines = [re.sub(r"^(\s*)else:\s*if\s*", r"\1elif ", line) for line in body_lines]
    body_lines = _collapse_dict_literals(body_lines)
    if _CHECKED_GENERATION and is_coroutine:
        body_lines = prune_false_branches(body_lines)

    out: list[str] = []
    result_counter = 0
    reserved_names = {param.name for param in parameters}
    if _CHECKED_GENERATION:
        reserved_names.update(re.findall(r"\b[A-Za-z_]\w*\b", "\n".join(body_lines)))

    # Determine indent unit (tabs in GDScript)
    # Find first non-empty line to calibrate
    first_nonblank_indent = 0
    for ln in body_lines:
        if ln.strip():
            first_nonblank_indent = indent_level(ln)
            break

    # Stack of (gd_indent_level, cpp_needs_close)
    # cpp_needs_close = True if this level opened a `{` that needs `}`
    block_stack: list[tuple[int, bool]] = []

    prev_gd_indent = first_nonblank_indent
    # Track whether the last emitted statement was an inline (no-block) if/elif/else.
    prev_was_inline = False

    # GDScript `match` → C++ if/else-if chain. Each entry: [gd_indent, cpp_expr,
    # is_first_case]. Cases are detected at gd_indent+1 and chained like else-if.
    match_stack: list[list] = []
    lambda_indents: list[int] = []

    for raw in body_lines:
        if not raw.strip():
            out.append("")
            continue

        if raw.lstrip().startswith("#"):
            out.append("\t" * base_indent + "// " + raw.lstrip()[1:])
            continue
        cur_gd_indent = indent_level(raw)
        code = raw.strip()
        while lambda_indents and cur_gd_indent <= lambda_indents[-1]:
            lambda_indents.pop()
        in_lambda = bool(lambda_indents)

        # Strip trailing inline `# comment` (string-aware) on code lines so it
        # doesn't leak into the translated statement (e.g. after an await timer).
        # Full-line comments (code starting with '#') are preserved for translate_line.
        if not code.startswith("#"):
            stripped = strip_inline_comment(code)
            if stripped.strip():
                code = stripped

        # A `for VAR in <array member>` loop: resolve VAR to the array's element
        # class so a `VAR.Method()` call inside resolves coroutine-ness correctly
        # (e.g. `for part in array_partbranch: part.Loop(false)` — Loop is a coroutine
        # in BlinkerBranch but not PartitionBranch).
        mfor = re.match(r"^for\s+(\w+)\s+in\s+(?:[\w.]+\.)?(\w+)\s*:", code)
        if mfor:
            arr_name = mfor.group(2)
            elem = CLASS_ARRAY_ELEM.get(_CUR_CLASS, {}).get(arr_name)
            if not elem:
                lt = LOCAL_TYPE_OVERRIDES.get((_CUR_CLASS, arr_name), "")
                lm = re.fullmatch(r"GdArray<(\w+)\s*\*>", lt)
                if lm:
                    elem = lm.group(1)
            if not elem:
                # Chained member (e.g. `instance_handler.instance_property_array`): look up across classes.
                cands = {e for m in CLASS_ARRAY_ELEM.values() for k, e in m.items() if k == arr_name}
                if len(cands) == 1:
                    elem = next(iter(cands))
            if elem:
                _CUR_VARTYPES[mfor.group(1)] = elem

        # Leaving a `match` body entirely (dedented to/below its own indent) ends it
        # BEFORE checking whether this line is a case of an enclosing `match`.
        while match_stack and cur_gd_indent <= match_stack[-1][0]:
            match_stack.pop()

        # ── GDScript `match` (needs cross-line state) ──────────────────────────
        # Accept both `match who:` and `match(who):` without stripping trailing `)` of a call like `match foo():`.
        match_open = re.match(r"^match\s+(.+?)\s*:$", code) or re.match(r"^match\((.+)\)\s*:$", code)
        case_emit = None        # set to the C++ line for a `match` case pattern
        is_case_branch = False  # like is_else_branch: suppress the dedent-close
        if (not match_open and match_stack
                and cur_gd_indent == match_stack[-1][0] + 1):
            # Inline case with a body on the same line: `"point": do_thing()`.
            mcase_inline = re.match(r'^("[^"]*"|\'[^\']*\'|-?\d+(?:\.\d+)?|\w+|_)\s*:\s+(\S.*)$', code)
            mcase = None if mcase_inline else re.match(r'^("[^"]*"|\'[^\']*\'|-?\d+(?:\.\d+)?|\w+|_)\s*:$', code)
            if mcase_inline:
                is_case_branch = True
                val = mcase_inline.group(1)
                stmt = translate_line(mcase_inline.group(2).strip())
                expr = match_stack[-1][1]
                first = match_stack[-1][2]
                if val == "_":
                    case_emit = (f"{{ {stmt} }}" if first else f"else {{ {stmt} }}")
                else:
                    cmp = f"{expr} == {translate_expr(val)}"
                    case_emit = (f"if ({cmp}) {{ {stmt} }}" if first
                                 else f"else if ({cmp}) {{ {stmt} }}")
                match_stack[-1][2] = False
            elif mcase:
                is_case_branch = True
                val = mcase.group(1)
                expr = match_stack[-1][1]
                first = match_stack[-1][2]
                if val == "_":
                    case_emit = "if (true) {" if first else "} else {"
                else:
                    cmp = f"{expr} == {translate_expr(val)}"
                    case_emit = (f"if ({cmp}) {{" if first
                                 else f"}} else if ({cmp}) {{")
                match_stack[-1][2] = False

        # else/elif at same or lower indent: the translate_line already emits `} else {`
        # so we should NOT emit a separate dedent-close for this line.
        is_else_branch = code.startswith("else") or code.startswith("elif")

        # Close blocks for every dedent step
        blocks_closed = 0
        while block_stack and cur_gd_indent < block_stack[-1][0]:
            level, needs_close = block_stack.pop()
            # An else/elif/case emits its OWN leading `}` for the block at its own
            # body level (cur_gd_indent+1). Deeper blocks dedented THROUGH must
            # still close normally (else nested if/else before an else loses a `}`).
            suppress = (is_else_branch or is_case_branch) and level == cur_gd_indent + 1
            if needs_close and not suppress:
                close_tabs = "\t" * (base_indent + len(block_stack))
                out.append(close_tabs + "}")
            blocks_closed += 1

        # Leaving a `match` body entirely (dedented to/below its own indent) ends it.
        while match_stack and cur_gd_indent <= match_stack[-1][0]:
            match_stack.pop()

        rel_indent = len(block_stack)
        tabs = "\t" * (base_indent + rel_indent)

        # `match EXPR:` opens no C++ block itself — its cases form an if/else-if
        # chain. Record the matched expression for the cases that follow.
        if match_open:
            mexpr = translate_expr(match_open.group(1))
            match_stack.append([cur_gd_indent, mexpr, True])
            out.append(tabs + f"// match {mexpr}")
            prev_was_inline = False
            prev_gd_indent = cur_gd_indent
            continue

        # Special case: `else: stmt` or `elif cond: stmt` one-liner following
        # a one-liner if (which didn't open a block).  In that case we must NOT
        # emit a leading `}` because no block was opened.
        is_oneliner_else = bool(re.match(r"^else:\s+\S", code))
        is_oneliner_elif = bool(re.match(r"^elif\s+.+:\s+\S", code))
        if case_emit is not None:
            translated = case_emit
        elif (is_oneliner_else or is_oneliner_elif) and prev_was_inline and blocks_closed == 0:
            # Rewrite: emit without `}` prefix
            if is_oneliner_else:
                m_e = re.match(r"^else:\s+(.+)$", code)
                stmt_cpp = _inline_body(m_e.group(1).strip())
                translated = f"else {{ {stmt_cpp} }}"
            else:
                m_ei = re.match(r"^elif\s+(.+):\s+(.+)$", code)
                if m_ei:
                    cond_cpp = translate_expr(m_ei.group(1))
                    stmt_cpp = _inline_body(m_ei.group(2).strip())
                    translated = f"else if ({cond_cpp}) {{ {stmt_cpp} }}"
                else:
                    translated = translate_line(code)
        elif is_else_branch and prev_was_inline and blocks_closed == 0:
            # Block `else:` / `elif:` whose matching `if` was an inline one-liner
            # (opened no block) — translate_line emits a leading `}` that would
            # wrongly close the enclosing block; drop it.
            translated = re.sub(r"^\}\s*", "", translate_line(code))
        else:
            lowered = None
            if _CHECKED_GENERATION and "await" in code:
                while True:
                    temporary = f"wiiu_await_{result_counter}"
                    result_counter += 1
                    if temporary not in reserved_names:
                        break
                lowered = lower_await_value(code, temporary, result_type)
            translated = translate_line(code) if lowered is None else lowered

        # Godot aborts the current script function on an invalid object access;
        # a native null dereference must not turn that source error into a crash.
        # Conditions retain their own short-circuit semantics. Inline branch
        # bodies are translated independently through _inline_body.
        if not re.match(r"^(?:if|elif|else|while|for|await|#)\b", code):
            pointer_types = {**CLASS_CPP_FIELDS.get(_CUR_CLASS, {}), **_CUR_LOCAL_TYPES,
                             **{param.name: param.cpp_type for param in parameters}}
            receivers = []
            for receiver in re.findall(r"(?<![\w>])([A-Za-z_]\w*)->", translated):
                if receiver not in receivers and pointer_types.get(receiver, "").endswith("*"):
                    receivers.append(receiver)
            for receiver in reversed(receivers):
                abort = "return;" if in_lambda or result_type == "void" else "return {};"
                translated = (f'if (!{receiver}) {{ WHBLogPrintf("[Script error] {_CUR_CLASS}: null {receiver}"); {abort} }} ' + translated)
        if re.search(r"\bfunc\s*\([^)]*\)\s*:", code):
            lambda_indents.append(cur_gd_indent)
        if is_coroutine and not in_lambda:
            masked, literals = _mask_string_literals(translated)
            if _CHECKED_GENERATION and result_type != "void":
                masked = re.sub(r"\breturn\b", "co_return", masked)
                masked = masked.replace("co_return;", "co_return co::cancelled;")
            else:
                masked = re.sub(r"\breturn\b[^;]*;", "co_return;", masked)
            translated = _restore_string_literals(masked, literals)

        out.append(tabs + translated)

        # Track whether this was an inline (block-free) if/else/elif
        opens_block = translated.rstrip().endswith("{")
        if opens_block:
            block_stack.append((cur_gd_indent + 1, True))
            prev_was_inline = False
        elif is_else_branch or re.match(r"^if(?:\s|\()", code):
            # One-liner if/else/elif — no block opened
            prev_was_inline = True
        else:
            prev_was_inline = False

        prev_gd_indent = cur_gd_indent

    # Close any still-open blocks
    while block_stack:
        top_indent, needs_close = block_stack.pop()
        if needs_close:
            close_tabs = "\t" * (base_indent + len(block_stack))
            out.append(close_tabs + "}")

    return out

def _inline_body(body: str) -> str:
    """Translate a one-line statement body that may hold several `;`-separated
    statements (`if c: a; b`). Wraps multiple statements in braces so a trailing
    `else`/`elif` doesn't bind to only the first one."""
    masked, literals = _mask_string_literals(body)
    parts = [_restore_string_literals(p.strip(), literals) for p in masked.split(";") if p.strip()]
    statements = [";" if part == "pass" else translate_line(part) for part in parts]
    if len(statements) <= 1:
        return statements[0] if statements else ";"
    return "{ " + " ".join(statements) + " }"

def unwrap_parentheses(expression: str) -> str:
    while expression.startswith("(") and expression.endswith(")"):
        masked, _ = _mask_string_literals(expression)
        depth = 0
        for index, character in enumerate(masked):
            if character == "(":
                depth += 1
            elif character == ")":
                depth -= 1
                if depth == 0:
                    break
        if depth or index != len(masked) - 1:
            break
        expression = expression[1:-1].strip()
    return expression


def lower_await_value(code: str, temporary: str, result_type: str) -> str | None:
    from gdscript_diagnostics import AWAIT_VALUE_STATEMENT

    statement = AWAIT_VALUE_STATEMENT.fullmatch(code)
    if statement is None:
        return None
    prefix, operand = statement.groups()
    operand = unwrap_parentheses(operand.strip())
    if operand in _CUR_SIGNALS:
        arity = _CUR_SIGNALS[operand]
        expression = (f"co::waitSignalValue({operand})" if arity == 1
                      else f"co::waitSignalArguments({operand}, {arity})")
    else:
        call = re.fullmatch(r"([A-Za-z_]\w*)\s*\(.*\)", operand)
        if not call:
            raise ValueError(f"unsupported awaited value: {code}")
        name = translate_func_name(call.group(1))
        method_result = CLASS_METHOD_RETURNS.get(_CUR_CLASS, {}).get(name)
        if not method_result or method_result == "void":
            raise ValueError(f"awaited method must provide a value: {code}")
        if name not in CLASS_COROUTINES.get(_CUR_CLASS, set()):
            return translate_line(f"{prefix} {operand}")
        expression = translate_expr(operand)

    abort = "co_return;" if result_type == "void" else "co_return co::cancelled;"
    statement_cpp = translate_line(f"{prefix} {temporary}")
    statement_cpp = statement_cpp.replace(temporary, f"*std::move({temporary})")
    return (f"auto {temporary} = co_await {expression};\n"
            f"\tif (!{temporary}) {abort}\n\t{statement_cpp}")


def _split_top_semicolons(code: str) -> list[str]:
    parts, cur, depth, in_str, quote, esc = [], [], 0, False, "", False
    for ch in code:
        if esc:
            cur.append(ch); esc = False; continue
        if in_str:
            cur.append(ch)
            if ch == "\\": esc = True
            elif ch == quote: in_str = False
            continue
        if ch in ('"', "'"):
            in_str = True; quote = ch; cur.append(ch)
        elif ch in "([{":
            depth += 1; cur.append(ch)
        elif ch in ")]}":
            depth = max(0, depth - 1); cur.append(ch)
        elif ch == ";" and depth == 0:
            s = "".join(cur).strip()
            if s: parts.append(s)
            cur = []
        else:
            cur.append(ch)
    s = "".join(cur).strip()
    if s: parts.append(s)
    return parts

def translate_line(code: str) -> str:
    """Translate a single GDScript statement/expression to C++."""

    # GDScript comment → C++ comment
    if code.startswith("#"):
        return "// " + code[1:].strip()

    # Semicolon-separated simple statements on one line (e.g. `var a; var b`,
    # `print("x"); return`). Don't split block openers (`if ...: a; b` is handled
    # by `_inline_body` below).
    if ";" in code and not re.match(r"^(?:if|elif|else|for|while|match)\b", code):
        stmts = _split_top_semicolons(code)
        if len(stmts) > 1:
            return " ".join(translate_line(s) for s in stmts)

    # Inline anonymous function connected to a signal:
    #   sig.connect(func(a, b):        →  sig->connect([=](Variant a, Variant b){
    #       <body>                            <body>
    #   )                                  });   (the lone `)` line, handled below)
    # The block colon makes translate_body open/close the lambda body braces; the
    # trailing `)` line becomes `);` so the connect() call is closed.
    m = re.match(r"^(.+?)\.connect\(\s*func\s*\((.*?)\)\s*:\s*$", code)
    if m:
        recv = translate_expr(m.group(1).strip())
        names = [re.split(r"\s*:\s*", p.strip())[0].strip()
                 for p in m.group(2).split(",") if p.strip()]
        params = ", ".join(f"Variant {n}" for n in names)
        return f"{recv}->connect([=]({params}){{"

    # The lone `)` that closes an inline-func connect() call (see above).
    if code == ")":
        return ");"

    # await EXPR / await(EXPR) → co_await <expr>
    #   await ...create_timer(t).timeout  → co_await co::wait(t)   (via API map)
    #   await obj.Coroutine(args)          → co_await obj->Coroutine(args)
    # Valid because any method containing `await` is emitted as a co::Task coroutine.
    if code.startswith("await ") or code.startswith("await("):
        rest = unwrap_parentheses(code[len("await"):].strip())
        # Awaiting an Object rather than its signal returns immediately in Godot.
        # In particular DeathManager awaits create_timer(2) without .timeout.
        if re.fullmatch(r"get_tree\s*\(\s*\)\s*\.\s*create_timer\s*\(.+\)", rest):
            return "(void)0; // await of a non-signal Timer returns immediately"
        if _CHECKED_GENERATION:
            if re.fullmatch(r"get_tree\s*\(\s*\)\s*\.\s*process_frame", rest):
                return "if (!(co_await co::waitSignal(frame_events::process))) co_return;"
            timer = re.fullmatch(
                r"(?:get_tree\s*\(\s*\)|OpenBRGlobal\.fetch_tree\s*\(\s*\)|tree)"
                r"\s*\.\s*create_timer\s*\((.+)\)\s*\.\s*timeout", rest
            )
            if timer:
                options = [translate_expr(option.strip()) for option in _split_top_commas(timer.group(1))]
                if len(options) >= 3:
                    if options[2] != "false":
                        raise ValueError("physics timers need a fixed-step scene tree")
                    del options[2]
                return f"if (!(co_await co::waitChecked({', '.join(options)}))) co_return;"
        rest_cpp = translate_expr(rest)
        if _CHECKED_GENERATION and rest_cpp.startswith(("g_app->reloadScene(", "g_app->quit(", "g_app->setPaused(")):
            return f"{rest_cpp};"
        # `await <call>` where the callee is a known NON-coroutine returns a value/
        # void synchronously — don't co_await (void isn't awaitable). co::wait(...),
        # signals and unknown callees stay awaitable.
        m_aw = re.match(r"^((?:\w+\s*(?:->|\.|::)\s*)*)(\w+)\s*\((.*)\)$", rest_cpp)
        if m_aw and not rest_cpp.startswith("co::"):
            name, recv = m_aw.group(2), m_aw.group(1).strip()
            callee_cls = None
            if recv == "":
                callee_cls = _CUR_CLASS
            else:
                rm = re.match(r"^(\w+)\s*(?:->|\.|::)$", recv)
                if rm:
                    rid = rm.group(1)
                    callee_cls = _CUR_CLASS if rid in ("self", "this") else rid if rid in CLASS_ALL_METHODS else _CUR_VARTYPES.get(rid)
            if (callee_cls and name in CLASS_ALL_METHODS.get(callee_cls, set())
                    and name not in CLASS_COROUTINES.get(callee_cls, set())):
                return f"{rest_cpp};"           # synchronous call — no await
        if rest_cpp.endswith("->animation_finished"):
            receiver = rest_cpp.removesuffix("->animation_finished")
            return f"if (!(co_await co::waitSignal({receiver} ? {receiver}->finishedSignal() : nullptr))) co_return;"
        if rest in _CUR_SIGNALS or re.fullmatch(r"[A-Za-z_]\w*(?:->[A-Za-z_]\w*)+", rest_cpp):
            return f"if (!(co_await co::waitSignal({rest_cpp}))) co_return;"
        if _CHECKED_GENERATION:
            if rest_cpp.startswith("co::wait("):
                rest_cpp = rest_cpp.replace("co::wait(", "co::waitChecked(", 1)
            return f"if (!(co_await {rest_cpp})) co_return;"
        return f"co_await {rest_cpp};"

    # Normalise `if(cond)` / `elif(cond)` / `while(cond)` (no space, GDScript
    # allows it) → `if (cond)` so the keyword handlers below match.
    code = re.sub(r"^(if|elif|while)\(", r"\1 (", code)

    # pass → (empty / comment)
    if code == "pass":
        return "// pass"

    # Inline one-liner: `if cond: stmt` (no block, same line). Split at the FIRST
    # top-level colon so a nested compound body (`if c: for x in y: z`) keeps its own
    # colon. GDScript also allows no space after the colon (`if dying:Perms()`).
    if re.match(r"^if\s+", code):
        ci = _first_top_colon(code)
        if ci != -1:
            body = code[ci + 1:].strip()
            cond = code[len("if"):ci].strip()
            if body:                       # inline (block form `if c:` has empty body)
                return f"if ({translate_expr(cond)}) {{ {_inline_body(body)} }}"

    # GDScript `else: if cond:` (an else whose only statement is a block-opening
    # if — how GDScript sometimes writes elif) → `} else if (cond) {`. The body
    # follows on the next indented lines (block managed by translate_body).
    m = re.match(r"^else:\s*if\s+(.+):$", code)
    if m:
        return f"}} else if ({translate_expr(m.group(1))}) {{"

    # Inline one-liner: `else: stmt` (no block, same line)
    m = re.match(r"^else:\s+(.+)$", code)
    if m:
        stmt_cpp = _inline_body(m.group(1).strip())
        return f"}} else {{ {stmt_cpp} }}"

    # Inline one-liner: `elif cond: stmt`
    m = re.match(r"^elif\s+(.+):\s+(.+)$", code)
    if m and not m.group(1).endswith(":"):
        cond_cpp = translate_expr(m.group(1))
        stmt_cpp = _inline_body(m.group(2))
        return f"}} else if ({cond_cpp}) {{ {stmt_cpp} }}"

    # if statement (block opener)
    if re.match(r"^if\s+", code) and code.endswith(":"):
        cond = code[3:-1].strip()
        cond_cpp = translate_expr(cond)
        return f"if ({cond_cpp}) {{"

    # elif statement
    if re.match(r"^elif\s+", code) and code.endswith(":"):
        cond = code[5:-1].strip()
        cond_cpp = translate_expr(cond)
        return f"}} else if ({cond_cpp}) {{"

    # else statement
    if code == "else:":
        return "} else {"

    # Inline one-liner for loop: `for VAR in ITER: STMT` (no block, same line).
    # GDScript allows a single statement on the same line as the for-header; the
    # block-form regex below ends in `:` and would miss it, leaving invalid C++.
    m = re.match(r"^for\s+(\w+)\s+in\s+(.+?):\s+(\S.*)$", code)
    if m:
        var = m.group(1)
        stmt_cpp = translate_line(m.group(3).strip())
        rng = range_loop_header(var, m.group(2))
        if rng:
            return f"{rng} {{ {stmt_cpp} }}"
        iterable = translate_expr(m.group(2))
        return f"for (auto& {var} : gd_iter({iterable})) {{ {stmt_cpp} }}"

    # for loop (block opener)
    m = re.match(r"^for\s+(\w+)\s+in\s+(.+):$", code)
    if m:
        var = m.group(1)
        rng = range_loop_header(var, m.group(2))
        if rng:
            return f"{rng} {{"
        iterable = translate_expr(m.group(2))
        return f"for (auto& {var} : gd_iter({iterable})) {{"

    # while loop
    m = re.match(r"^while\s+(.+):$", code)
    if m:
        cond = translate_expr(m.group(1))
        return f"while ({cond}) {{"

    # match statement → switch (best effort)
    m = re.match(r"^match\s+(.+):$", code)
    if m:
        expr = translate_expr(m.group(1))
        return f"// TRANSPILER: match({expr}) — convert to switch/if-chain\n\t// switch ({expr}) {{"

    # match case pattern (indented line starting with a value then :)
    m = re.match(r"^(\w+|\"[^\"]*\"|_):$", code)
    if m:
        val = m.group(1)
        if val == "_":
            return "// default:"
        return f"// case {val}:"

    # return
    m = re.match(r"^return\b\s*(.*)", code)
    if m:
        val = translate_expr(m.group(1))
        if val.strip():
            return f"return {val};"
        return "return;"

    # var declaration inside function
    m = re.match(r"^var\s+(\w+)\s*(?::\s*([^\s=]+))?\s*(?::?=\s*(.+))?$", code)
    if m:
        vname = sanitize_ident(m.group(1))
        vtype = (m.group(2) or "").strip()
        raw_val = (m.group(3) or "").strip()
        vval = translate_expr(raw_val)
        if (_CUR_CLASS, vname) in LOCAL_TYPE_OVERRIDES:
            cpp_type = LOCAL_TYPE_OVERRIDES[(_CUR_CLASS, vname)]
        elif vname in _CUR_LOCAL_TYPES:
            # Member-based inference typed this untyped local as a concrete class.
            cpp_type = _CUR_LOCAL_TYPES[vname]
        elif vtype:
            cpp_type = map_type(vtype)
        elif raw_val.startswith(('"', "'")):
            # `var x = "…"` — `auto` deduces const char* (breaks a later `x = <string>`
            # assignment); a GDScript String is a std::string.
            cpp_type = "std::string"
        elif raw_val.startswith(("[", "{")):
            # array/dict literal — `auto` can't deduce from a braced-init-list;
            # infer a concrete GdArray / std::unordered_map instead.
            cpp_type = infer_cpp_type("", sanitize_default(raw_val), raw_val)
        elif raw_val in ("null", "nullptr"):
            # `var x = null` is a nullable object/node ref (deducing nullptr_t
            # would break the later `x = some_node` assignment and `x->...`).
            cpp_type = "Node*"
        elif raw_val:
            cpp_type = "auto"            # has a value → deduce
        else:
            cpp_type = "Variant"         # untyped, no default → dynamic value
        if vname and cpp_type not in ("auto", "Variant"):
            _CUR_VARTYPES[vname] = cpp_type.rstrip("*").strip()
        if vval:
            if cpp_type == "AnimationPlayerRef*":
                vval = f"gd_as_anim_player(gd_node({vval}))"
            elif cpp_type.endswith("*") and "[" in raw_val and cpp_type not in ("AudioStream*", "StandardMaterial3D*"):
                vval = f"static_cast<{cpp_type}>(gd_node({vval}))"
            return f"{cpp_type} {vname} = {vval};"
        else:
            return f"{cpp_type} {vname} = {default_value_for_type(cpp_type)};"

    # const inside function
    m = re.match(r"^const\s+(\w+)\s*(?::\s*([^\s=]+))?\s*=\s*(.+)$", code)
    if m:
        vname = "gd_template" if m.group(1) == "template" else m.group(1)
        vtype = (m.group(2) or "").strip()
        vval = translate_expr(m.group(3).strip())
        cpp_type = map_type(vtype) if vtype else "auto"
        return f"const {cpp_type} {vname} = {vval};"

    control_position = re.fullmatch(r"(.+)\.position\s*=(?!=)\s*Vector2\((.*)\)", code)
    if control_position:
        receiver, values = control_position.groups()
        axes = _split_top_commas(values)
        if len(axes) == 2:
            return f"gd_node({translate_expr(receiver)})->setLocalPosition(Vector3({translate_expr(axes[0].strip())}, {translate_expr(axes[1].strip())}, 0));"

    origin_assignment = re.fullmatch(r"(.+)\.transform\.origin\s*=(?!=)\s*(.+)", code)
    if origin_assignment:
        receiver, value = origin_assignment.groups()
        return f"gd_node({translate_expr(receiver)})->setLocalPosition({translate_expr(value)});"

    global_assignment = re.fullmatch(r"(.+)\.(global_transform|global_position)\s*=\s*(.+)", code)
    if global_assignment:
        receiver, property_name, value = global_assignment.groups()
        setter = "setGlobalTransform" if property_name == "global_transform" else "setGlobalPosition"
        return f"gd_node({translate_expr(receiver)})->{setter}({translate_expr(value)});"


    speaker_assignment = re.fullmatch(r"(\w+)\s*=\s*((?:self\.)?get_parent\(\)(?:\.get_child\(\d+\))?)", code)
    if speaker_assignment and CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).get(speaker_assignment.group(1)) == "AudioChannelHandle":
        return f'{speaker_assignment.group(1)} = gd_get_speaker(gd_node({translate_expr(speaker_assignment.group(2))})->nodePathFor("."));'

    ma_node = re.match(r'^([A-Za-z_]\w*)\s*=\s*get_node\((.+)\)$', code)
    if ma_node and _CUR_VARTYPES.get(ma_node.group(1)) in ("AudioChannelHandle", "AudioStreamPlayer", "AudioStreamPlayer3D"):
        return f"{ma_node.group(1)} = gd_get_speaker({translate_expr(ma_node.group(2))});"

    if ma_node:
        target=CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).get(ma_node.group(1), _CUR_LOCAL_TYPES.get(ma_node.group(1), ""))
        if target.endswith("*") and target[:-1] in CLASS_CPP_FIELDS and target!="Node*":
            return f"{ma_node.group(1)} = gd_script_cast<{target[:-1]}>(get_node({translate_expr(ma_node.group(2))}));"

    # A GDScript node reference denotes its attached script as well as its
    # engine host. In particular `isFound` from get_children() may be a
    # StaticBody3D with an InteractionBranch script, not an InteractionBranch
    # C++ object. Never downcast that host by an implicit permissive conversion.
    script_assignment=re.fullmatch(r"(\w+)\s*=\s*(?!=)(.+)",code)
    if script_assignment:
        name,expression=script_assignment.groups()
        target=CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).get(name, _CUR_LOCAL_TYPES.get(name, ""))
        if target == "AnimationPlayerRef*" and ("get_child" in expression or "get_node" in expression):
            return f"{name} = gd_as_anim_player(gd_node({translate_expr(expression)}));"
        if target.endswith("*") and target[:-1] in CLASS_CPP_FIELDS and target!="Node*":
            return f"{name} = gd_script_cast<{target[:-1]}>(gd_node({translate_expr(expression)}));"

    # Record local var types for downstream dict/string/coroutine checks.
    # Dead Steam-era call in MP_PacketManager targeting removed MP_LobbyUI method
    if code.strip() == "lobby_ui.UpdateMatchInformation(dict)":
        return "// MP_LobbyUI::UpdateMatchInformation removed in source"
    # Variant RHS isn't ambiguous (operator=(char) vs operator=(string)). Only when
    # the final member is a known string member; gd_str() is identity for strings.
    if STRING_MEMBERS:
        ma = re.match(r"^([A-Za-z_][\w.\[\]]*)\s*=\s*([^=].*)$", code)
        if ma:
            lhs, rhs = ma.group(1), ma.group(2)
            tail = lhs.split(".")[-1]
            is_str_lhs = (
                (tail in (STRING_MEMBERS | {"text"}) and ("." in lhs or CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).get(lhs) == "std::string"))
                or _CUR_VARTYPES.get(lhs) == "std::string"
            )
            if is_str_lhs and not rhs.lstrip().startswith(('"', "'")):
                return f"{translate_expr(lhs)} = gd_str({translate_expr(rhs)});"

    # print(a, b, c) → GDScript concatenates the args into one line; build a single
    # std::string and log it with %s (WHBLogPrintf is printf-style — passing mixed
    # args directly would fail for std::string/Variant operands).
    mprint = re.match(r"^print\s*\((.*)\)\s*$", code)
    if mprint:
        inner = mprint.group(1).strip()
        if not inner:
            return 'WHBLogPrintf("%s", "");'
        args = _split_top_commas(inner)
        joined = " + ".join(f"gd_str({translate_expr(a.strip())})" for a in args if a.strip())
        return f'WHBLogPrintf("%s", ({joined}).c_str());'

    # Generic expression/statement — apply API map
    translated = translate_expr(code)

    # A bare (non-awaited) call to a coroutine method is GDScript fire-and-forget;
    # its C++ Task is lazy, so wrap it in co::detach(...) to actually start it:
    #   BlinkMarker()            -> co::detach(BlinkMarker())
    #   obj->StartRoutine(x)     -> co::detach(obj->StartRoutine(x))
    if COROUTINE_FUNCS:
        mcall = re.match(r"^((?:\w+\s*(?:\[[^\n]*\])?\s*(?:->|\.|::)\s*)*)(\w+)\s*\((.*)\)\s*$", translated)
        if mcall and mcall.group(2) in COROUTINE_FUNCS:
            name = mcall.group(2)
            recv = mcall.group(1).strip()
            # Resolve the callee's class so a name that is a coroutine in one class
            # but a plain method in another (LoadShells, SpawnShells, Shake) isn't wrongly
            # detached. Supports chained receivers like `property->cam_shaker->Shake()`.
            callee_cls = None
            if recv == "":
                callee_cls = _CUR_CLASS
            else:
                # Mask complete index expressions before splitting receiver hops;
                # their own arrows are unrelated to the receiver's element type.
                masked=[];depth=0
                for char in recv:
                    if char=="[":
                        if depth==0:masked.append("[]")
                        depth+=1
                    elif char=="]":depth-=1
                    elif depth==0:masked.append(char)
                indexed="".join(masked)
                hops = [h for h in re.split(r"\s*(?:->|\.|::)\s*", indexed) if h]
                if hops:
                    first=hops[0].removesuffix("[]")
                    cur = _CUR_CLASS if first in ("self", "this") else (first if first in CLASS_ALL_METHODS else _CUR_VARTYPES.get(first))
                    if hops[0].endswith("[]"):
                        cur=CLASS_ARRAY_ELEM.get(_CUR_CLASS,{}).get(first)
                    for hop in hops[1:]:
                        field=hop.removesuffix("[]")
                        if cur and cur in CLASS_CPP_FIELDS and field in CLASS_CPP_FIELDS[cur]:
                            t = CLASS_CPP_FIELDS[cur][field]
                            if hop.endswith("[]"):
                                element=re.fullmatch(r"GdArray<(\w+)\s*\*>",t)
                                t=element.group(1) if element else ""
                            t=t.rstrip("*").strip()
                            cur = t if t in CLASS_ALL_METHODS else None
                        else:
                            cur = None
                            break
                    callee_cls = cur
            # If we know the class and it actually declares this method, trust its
            # own coroutine-ness; otherwise fall back to the global name set.
            if callee_cls and name in CLASS_ALL_METHODS.get(callee_cls, set()):
                is_coro = name in CLASS_COROUTINES.get(callee_cls, set())
            else:
                is_coro = True   # name is in COROUTINE_FUNCS and receiver unknown
            if (recv == "OpenBRGlobal." and name in ("action", "interact_with")) or (recv=="SceneChanger." and name=="change"):
                is_coro = False
            if is_coro:
                translated = f"co::detach({translated})"

    # Add semicolon unless the line is a block opener (`{`), already terminated,
    # a comment, or a pure block-closer. Note `}` alone is NOT excluded so that an
    # assignment whose value ends in `}` (e.g. `x = {}`) is still terminated.
    _t = translated.rstrip()
    if (translated and not translated.endswith(("{", ";", "//"))
            and not translated.startswith("//")
            and _t not in ("}", "};", "} else {")):
        translated += ";"

    return translated

def translate_expr(expr: str) -> str:
    """Translate a GDScript expression to C++."""
    if not expr:
        return expr
    for sv, st in list(_CUR_VARTYPES.items()):
        if st == "std::string":
            expr = re.sub(rf"\b{re.escape(sv)}\s*==\s*null\b", f"{sv}.empty()", expr)
            expr = re.sub(rf"\b{re.escape(sv)}\s*!=\s*null\b", f"!{sv}.empty()", expr)

    result, literals = _mask_string_literals(expr)
    result = _dictionary_literals(result)
    # GDScript resolves a typed instance's class constant statically, including
    # when that instance is null. Emitting pointer access adds a false null guard.
    def constant_access(match):
        parts=match.group(0).split(".")
        current = _CUR_CLASS if parts[0] in ("self","this") else parts[0] if parts[0] in CLASS_CONSTANTS else _CUR_VARTYPES.get(parts[0], _CUR_LOCAL_TYPES.get(parts[0], "").rstrip("*"))
        for member in parts[1:]:
            owner=current
            while owner:
                if member in CLASS_CONSTANTS.get(owner,set()):
                    if member==parts[-1]: return owner+"::"+member
                    return match.group(0)
                owner=CLASS_BASES.get(owner,"")
            current=CLASS_CPP_FIELDS.get(current,{}).get(member,"").rstrip("*")
            if not current: break
        return match.group(0)
    result=re.sub(r"(?<![\w.])(?:[A-Za-z_]\w*\.)+[A-Za-z_]\w*",constant_access,result)
    # Dynamic dictionaries use subscript fields; Node properties of a value held
    # in a dictionary must act on the real node rather than a Variant placeholder.
    indexed = r"(?<![\w.>])((?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:\[[^\[\]]+\])+?)"
    result = re.sub(indexed + r"\.(text|visible|position|rotation_degrees)\b", r"gd_node(\1)->\2", result)
    result = re.sub(indexed + r"\.(allow_all_items)\b", r'\1["\2"]', result)
    result = re.sub(r"\btemplate\b", "gd_template", result)
    result = re.sub(r"(?<!\.)\bdefault\b", "gd_default", result)
    result = re.sub(r"(?<!\.)\bnew\b(?!\s*(?:\(|[A-Z_]))", "gd_new", result)

    result = re.sub(r"\b(?!OpenBRGlobal\b)([A-Za-z_]\w*)\.action\(", r"gd_dispatch_action(\1, ", result)
    result = re.sub(r"\bsuper\.([A-Za-z_]\w*)", lambda m: CLASS_BASES.get(_CUR_CLASS,"Node") + "::" + translate_func_name(m.group(1)), result)
    result = re.sub(r"\bMatchFixingHandler\.get_default_json", "MatchFixingHandler::get_default_json", result)
    for name, kind in CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).items():
        if kind == "AudioChannelHandle":
            result = result.replace(name + ".stop()", "g_audio->stopSpeaker(" + name + ")")
    result = re.sub(r"([A-Za-z_]\w*(?:\[[^\[\]]+\])*)\.(global_rank|details|score|steam_id)\b", r'\1["\2"]', result)
    result = re.sub(r"(\b\w+|\([^()]*\))\s*\*\*\s*(\w+)", r"gd_pow(\1,\2)", result)
    # Apply all API mappings
    result = apply_api_map(result)
    result = result.replace(".mesh.surface_get_material(", ".get_active_material(")
    result = result.replace("StandardMaterial3D.SHADING_MODE_PER_VERTEX", "StandardMaterial3D::SHADING_MODE_PER_VERTEX")
    result = result.replace("StandardMaterial3D.SPECULAR_DISABLED", "StandardMaterial3D::SPECULAR_DISABLED")
    result = re.sub(r"\bload\((__STR_LITERAL_\d+__)\)", r"gd_load_texture(\1)", result)

    # GDScript membership `X in COLLECTION` → gd_in(X, COLLECTION). (The for-loop
    # `for x in y:` is handled earlier in translate_line, so this only sees the
    # boolean `in` operator.) Operands: a literal/placeholder or a full dotted/indexed chain.
    result = re.sub(
        r"((?:\"?[A-Za-z_0-9]\w*\"?)(?:(?:->|\.)[A-Za-z_]\w*|\[[^\[\]]*\]|\([^()]*\))*)\s+in\s+"
        r"([A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*|\[[^\[\]]*\]|\([^()]*\))*)",
        r"gd_in(\1, \2)", result)

    # GDScript empty-array comparison: `x == []` / `x != []` → `x.empty()` / `!x.empty()`
    result = re.sub(r"([A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*|\[[^\[\]]*\]|\([^()]*\))*)\s*==\s*\[\s*\]", r"\1.empty()", result)
    result = re.sub(r"([A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*|\[[^\[\]]*\]|\([^()]*\))*)\s*!=\s*\[\s*\]", r"!\1.empty()", result)
    result = re.sub(r"\.add_child\.call_deferred\(", ".addChild(", result)

    # GDScript array literal [...] → {...} (initializer list). Only when `[`
    # starts a value (start, after `return`, or after an operator / `(` / `,` /
    # `%` etc.) — never after an identifier/`]`/`)`, which would be index access.
    result = re.sub(r"(^|[=(,%+\-*/<>&|!?:]\s*|\breturn\s+)\[([^\[\]]*)\]", r"\1{\2}", result)

    result=re.sub(r"(__STR_LITERAL_\d+__)\s*%", r"std::string(\1) %", result)
    result=re.sub(r"%\s*\{([^{}]*)\}",r"% GdFmtArgs{\1}",result)

    # GDScript type checks: `value is Type` → godot_is_type<Type>(value). The
    # operand is a postfix chain: identifier then any of .member / ->member / [index] / (args).
    result = re.sub(
        r"([A-Za-z_]\w*(?:(?:->|\.)[A-Za-z_]\w*|\[[^\[\]]*\]|\([^()]*\))*)\s+is\s+([A-Za-z_]\w*)",
        lambda m: (f'gd_engine_is_type({m.group(1)}, "{m.group(2)}")'
                   if m.group(2) == "StaticBody3D" else f"godot_is_type<{m.group(2)}>({m.group(1)})"), result)

    # Dictionary dot-access: `dict.key` is subscript in GDScript → `dict["key"]`.
    # 1) Known dict variables in scope (locals, params, class members).
    # 2) Known dict member fields across classes (e.g. GlobalVariables.active_match_customization_dictionary.X,
    #    game_state.MAIN_active_sequence_dict.X, MAIN_inventory_by_socket[a][b].X, user_inventory[i].X).
    _GLOBAL_DICT_CHAINS = (
        "active_match_customization_dictionary",
        "stashed_match_customization_dictionary",
        "previous_match_customization_differences",
        "debug_match_customization",
        "MAIN_active_round_dict",
        "MAIN_active_sequence_dict",
        "MAIN_active_sequence_dict_send",
        "MAIN_active_match_result_statistics",
        "default_customization_dictionary",
        "active_customization_dictionary",
    )
    def _dict_sub(m: re.Match) -> str:
        key = m.group(2)
        if key in _DICT_METHODS:
            return m.group(0)
        return f'{m.group(1)}["{key}"]'
    for dv in _CUR_DICT_VARS | set(_GLOBAL_DICT_CHAINS):
        result = re.sub(rf'(\b{re.escape(dv)}(?:\[[^\[\]]+\])*)\s*\.\s*([A-Za-z_]\w*)\b(?!\s*\()',
                        _dict_sub, result)
    # 3) Indexed dict elements (MAIN_inventory_by_socket[s][g].key, user_inventory[i].key, LOBBY_MEMBERS[i].key)
    for arr_d in ("MAIN_inventory_by_socket", "user_inventory", "LOBBY_MEMBERS",
                  "instance_dictionary", "instance_dictionary_test",
                  "previous_member_steamid_array", "current_member_steamid_array"):
        result = re.sub(rf'(\b{arr_d}(?:\[(?:[^\[\]]|\[[^\[\]]*\])+\])+)\s*\.\s*([A-Za-z_]\w*)\b(?!\s*\()',
                        _dict_sub, result)
    # 4) Nested dict keys on loop vars / chained subscripts: any `.key` where `key` is
    # a known MP dictionary key and the receiver is NOT a known typed class instance.
    _MP_DICT_ONLY_KEYS = (
        "round_property_array|item_properties|shell_load_properties|round_index|"
        "max_per_player|max_on_table|is_ingame|sequence_index|number_of_blanks|"
        "number_of_lives|number_of_items|sequence_in_shotgun|steam_name|"
        "active_user_id|item_instance|item_name|item_id|user_id|socket_number|cpu_enabled|user_name|"
        "local_grid_position|local_grid_rotation|"
        "id_most_damage|id_most_deaths|id_the_chimney|id_least_careful|"
        "id_most_resourceful|id_the_wealthiest|sent_from_socket|socket_to_shoot|"
        "shooter_shell|shooter_sequence_length_after_eject|shooter_socket_self|"
        "shooter_socket_target|shooter_socket_target_direction|barrel_sawed_off|"
        "ending_turn_after_shot|direction_to_look|local_grid_index|is_last_item|"
        "sockets_ending_item_grabbing|item_socket_number|stealing_item|"
        "ending_turn_after_item_use|current_shell_in_chamber|phone_verbal_shell|"
        "phone_verbal_index|has_exit_animation|item_selected_socket_number|"
        "item_selected_local_grid_index|timeout_type|ending_turn_after_timeout|"
        "next_turn_socket|round_dictionary|first_turn_socket|"
        "socket_inventories_to_remove|running_intro|sockets_to_begin_item_grabbing_on|"
        "sequence_dictionary|socket_to_pass_turn_to|from_socket|passing_next_turn|"
        "shotgun_empty|user_won_game_at_socket|match_result_statistics|"
        "instance_dict|environmental_event|entry_allowed|host_version|"
        "confirmed|skipping_intro|number_of_rounds|starting_health"
    )
    def _is_typed_object_var(recv: str, preceded_by_dot: bool = False) -> bool:
        if recv in ("GlobalVariables", "GlobalSteam", "self", "this"):
            return True
        if "[" in recv:
            base = recv.split("[", 1)[0]
            if base == "user_properties":
                return True
            if CLASS_ARRAY_ELEM.get(_CUR_CLASS, {}).get(base):
                return True
            if any(base in m for m in CLASS_ARRAY_ELEM.values()):
                return True
            vt = _CUR_VARTYPES.get(base, "")
            if vt.startswith("GdArray<") and "*" in vt:
                return True
            lt = LOCAL_TYPE_OVERRIDES.get((_CUR_CLASS, base), "")
            if lt.startswith("GdArray<") and "*" in lt:
                return True
            return False
        if recv in _CUR_DICT_VARS:
            return False
        t = _CUR_VARTYPES.get(recv)
        if t and t not in ("Variant", "GdDict", "auto", ""):
            return True
        ct = CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).get(recv, "")
        if ct and ct not in ("Variant", "GdDict", "auto", "") and not ct.startswith("GdArray<"):
            return True
        # Chained field on another class (ONLY when preceded by `.` or `->`, e.g. `intermed.intermed_properties`, `button_class_main.segment`)
        if preceded_by_dot:
            for fields in CLASS_CPP_FIELDS.values():
                ft = fields.get(recv, "")
                if ft.endswith("*") and ft[:-1] in CLASS_ALL_METHODS:
                    return True
        return False
    for _ in range(3):
        next_res = re.sub(rf'(?:(\.|->))?([A-Za-z_]\w*(?:\[(?:[^\[\]]|\[[^\[\]]*\])+\])*)\s*\.\s*({_MP_DICT_ONLY_KEYS})\b(?!\s*\()',
                          lambda m: (m.group(0)
                                     if (_is_typed_object_var(m.group(2), bool(m.group(1)))
                                         or (m.group(3) in CLASS_FIELDS.get(_CUR_CLASS, set()) and m.group(2) in ("self", "this")))
                                     else f'{m.group(1) or ""}{m.group(2)}["{m.group(3)}"]'),
                          result)
        if next_res == result:
            break
        result = next_res

    result = re.sub(r"([A-Za-z_]\w*(?:->\w+)?)\.strip_edges\(\)", r"gd_strip_edges(\1)", result)
    result = re.sub(r"(\bgd_str\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.pad_zeros\(([^()]+)\)", r"gd_pad_zeros(\1, \2)", result)
    result = re.sub(r"(\btr\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.to_upper\(\)", r"gd_to_upper(\1)", result)
    result = re.sub(r"(\btr\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.to_lower\(\)", r"gd_to_lower(\1)", result)
    result = re.sub(r"(\btr\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.left\(([^()]+)\)", r"gd_left(\1, \2)", result)
    result = re.sub(r"(\btr\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.right\(([^()]+)\)", r"gd_right(\1, \2)", result)
    result = re.sub(r"(\btr\([^()]+\)|[A-Za-z_]\w*(?:->\w+)?)\.replace\(([^(),]+),\s*([^()]+)\)", r"gd_replace(\1, \2, \3)", result)
    # Wrap bare member-function callbacks in connect("sig", Method) → lambda
    def _wrap_connect_cb(m: re.Match) -> str:
        sig, cb = m.group(1), m.group(2)
        if cb in CLASS_ALL_METHODS.get(_CUR_CLASS, set()):
            if cb == "_on_focus_changed":
                return f'connect({sig}, [this](Node* c){{ {cb}(c); }})'
            return f'connect({sig}, [this]{{ {cb}(); }})'
        return m.group(0)
    result = re.sub(r'connect\((__STR_LITERAL_\d+__),\s*([A-Za-z_]\w*)\)', _wrap_connect_cb, result)
    # Convert member access `ident.member` → `ident->member` for object refs
    # (managers/nodes are pointers). Applied repeatedly so whole chains convert
    # (a.b.c → a->b->c), but value-type tails keep `.`: vector/colour components
    # and std::vector/std::string methods that the API map already produced.
    _VALUE_TAILS = (
        r"(?:x|y|z|w|r|g|b|a|first|second)\b|"               # Vector*/Colour/pair fields
        r"(?:size|length|empty|append|push_back|pop_back|clear|"
        r"front|back|begin|end|erase|insert|find|substr|c_str|at|count|"
        r"has|remove_at|is_empty|pop_front|pick_random|shuffle|duplicate|"
        r"assign_back|push_front)\("                         # std/GdArray value methods
    )
    # Left side may be an identifier, an index access `arr[i]` or a call `f()`,
    # so `seq[0].field`/`get_node(p).pos` become `seq[0]->field`/`...->pos`.
    # Also rewrite uppercase pointer fields of the current class (e.g. `LobbyManager::MP`).
    for fname, ftype in CLASS_CPP_FIELDS.get(_CUR_CLASS, {}).items():
        if fname[:1].isupper() and ftype.endswith("*"):
            result = re.sub(rf"\b{re.escape(fname)}\.(?!(?:{_VALUE_TAILS}))([A-Za-z_])", rf"{fname}->\1", result)
    _member_re = re.compile(rf"(\b[a-z_]\w*|\]|\))\.(?!(?:{_VALUE_TAILS}))([A-Za-z_])")
    for _ in range(8):   # bounded fixpoint for chained accesses
        new_result = _member_re.sub(r"\1->\2", result)
        if new_result == result:
            break
        result = new_result

    # Parenthesized conditions: (cond) — keep as-is
    # GDScript not/and/or already handled by API map

    # Type casts: float(x) → (float)(x), int(x) → gd_to_int(x) (handles string/Variant/float/int)
    result = re.sub(r"\bfloat\(([^\)]+)\)", r"(float)(\1)", result)
    result = re.sub(r"\bint\(([^\)]+)\)", r"gd_to_int(\1)", result)
    result = re.sub(r"\bbool\(([^\)]+)\)", r"(bool)(\1)", result)

    # GDScript ternary: x if cond else y → (cond) ? x : y
    m = re.match(r"^(.+)\s+if\s+(.+)\s+else\s+(.+)$", result)
    if m:
        val_true = translate_expr(m.group(1).strip())
        cond = translate_expr(m.group(2).strip())
        val_false = translate_expr(m.group(3).strip())
        result = f"({cond}) ? {val_true} : {val_false}"

    for name, kind in {**CLASS_CPP_FIELDS.get(_CUR_CLASS, {}), **_CUR_LOCAL_TYPES}.items():
        if kind.endswith("*"):
            result = re.sub(rf"\b{re.escape(name)}\.(clear|size|empty)\(", rf"{name}->\1(", result)
    result = result.replace("std::max(", "gd_max(").replace("std::min(", "gd_min(")
    result = re.sub(r"(?<![\w:])log\(", "gd_log(", result)
    result = result.replace("get_window().size", "get_window()->size")
    result = re.sub(r"->transform->origin", "->position", result)
    result = re.sub(r"->modulate\b", "->modulateColor", result)
    result = re.sub(r"->visible_ratio\b(?!\s*=(?!=))", "->get_visible_ratio()", result)
    result = _restore_string_literals(result, literals)
    return result

# ─── Code Generator ──────────────────────────────────────────────────────────

HEADER_PREAMBLE = """\
// AUTO-GENERATED by gd_to_cpp_transpiler.py
// Source: {source_file}
// DO NOT EDIT THIS HEADER — regenerate from source .gd or update the transpiler.
// Manual review required for sections marked: TRANSPILER:
#pragma once
#include <string>
#include <vector>
#include <unordered_map>
#include <functional>
#include "scene/node.h"
#include "math/vec3.h"
#include "math/mat4.h"
#include "audio/audio_engine.h"
#include "core/timer_queue.h"
#include "core/co_task.h"
#include "core/godot_file_access.h"
#include "scene/autoplay_runtime.h"
"""

IMPL_PREAMBLE = """\
// AUTO-GENERATED by gd_to_cpp_transpiler.py
// Source: {source_file}
#include "{header_name}"
#include <whb/log.h>
#include <cmath>
#include <algorithm>
#include "core/godot_compat.h"
#include "input/input_manager.h"
// External runtime singletons (defined in main.cpp)
extern AudioEngine*   g_audio;
extern TimerQueue*    g_timers;
extern class SceneManager* g_scene;
extern class AppController* g_app;
extern InputManager*  g_input;
// Resolve an absolute scene path (@onready $"…"/get_node). Defined in main.cpp
// where SceneManager is complete — generated TUs only forward-declare it.
Node* gd_get_node(const std::string& path);
int gd_get_speaker(const std::string& path);
"""

def script_method_registrations(cls: ClassDef) -> list[str]:
    # These are the types representable by the runtime's signal Variant.
    supported = {"Variant", "bool", "int", "float", "double", "std::string", "Vec2", "Vec3", "InputEvent*"}
    methods = []
    for var in cls.vars:
        if var.cpp_type in ("bool", "int", "float", "double"):
            conversion = "static_cast<bool>(args[0])" if var.cpp_type == "bool" else f"static_cast<{var.cpp_type}>(args[0].asDouble())"
            methods.append(f'\t\tregisterScriptMethod("__property_{var.name}", 1, [this](std::span<const Variant> args) {{ if (args.size() != 1) return false; this->{var.name} = {conversion}; return true; }});')
    for fn in cls.funcs:
        types = [parameter.cpp_type or "Variant" for parameter in fn.params]
        if any(kind not in supported for kind in types):
            continue
        methods.append(f'\t\tregisterScriptMethod("{fn.name}", {len(types)}, [this](std::span<const Variant> args) {{')
        methods.append(f"\t\t\tif (args.size() != {len(types)}) return false;")
        arguments = []
        for index, kind in enumerate(types):
            arg = f"args[{index}]"
            if kind == "Variant":
                arguments.append(arg)
                continue
            if kind in ("float", "double"):
                accepted = " && ".join(f"!std::holds_alternative<{t}>({arg}.value)"
                                       for t in ("float", "double", "int", "int64_t"))
                methods.append(f"\t\t\tif ({accepted}) return false;")
                arguments.append(f"static_cast<{kind}>({arg}.asDouble())")
                continue
            methods.append(f"\t\t\tif (!std::holds_alternative<{kind}>({arg}.value)) return false;")
            arguments.append(f"std::get<{kind}>({arg}.value)")
        call = f"this->{translate_func_name(fn.name)}({', '.join(arguments)})"
        if func_is_coroutine(fn):
            call = f"co::detach({call})"
        methods.extend([f"\t\t\t{call};", "\t\t\treturn true;", "\t\t});"])
    return methods


NODE_SHARED_FIELDS = {
    "alias":"std::string", "alias_right_click":"std::string", "alias_scroll_up":"std::string", "alias_scroll_down":"std::string",
    "itemName":"std::string", "isPlayerSide":"bool", "interactionAllowed":"bool",
    "interactionInvalid":"bool", "dealerGridIndex":"int", "itemGridIndex":"int",
    "sound_pickup":"AudioStream*", "sound_placeDown":"AudioStream*", "dealerGridName":"Node*", "whichSide":"std::string", "hasBegun":"bool",
    "lerpEnabled":"bool", "locationInDynamicArray":"int", "activeIndex":"int",
    "local_grid_index":"int", "socket_number":"int", "item_id":"int",
    "which_hand_to_grab_with":"std::string", "snapping_to_max":"bool", "snapping_to_min":"bool",
}
def member_declaration(kind, name, default):
    if NODE_SHARED_FIELDS.get(name) == kind:
        return f"{kind}& {name} = (Node::{name} = {default}, Node::{name});"
    if kind.rstrip("*").strip()==name: kind="class "+kind
    return f"{kind} {name} = {default};"


def generate_header(cls: ClassDef) -> str:
    lines: list[str] = []
    src = cls.source_file or "unknown"
    lines.append(HEADER_PREAMBLE.format(source_file=src))

    # Forward declarations for custom pointer types used anywhere in the header:
    # member vars AND function return types / parameter types.
    fwd_types: set[str] = set()
    for v in cls.vars:
        fwd_types.update(custom_pointer_types(v.cpp_type))
    for fn in cls.funcs:
        fwd_types.update(custom_pointer_types(function_result(fn)))
        for p in fn.params:
            fwd_types.update(custom_pointer_types(p.cpp_type))
    fwd_types.discard(cls.class_name)   # never forward-declare self
    for t in sorted(fwd_types):
        lines.append(f"class {t};")
    if fwd_types:
        lines.append("")

    # Class declaration
    base = cls.extends if cls.extends else "Node"
    # Map Godot base classes to C++ equivalents
    # Godot engine node/resource base classes all collapse to the port's Node.
    # Custom bases (another generated .gd class, e.g. ShellSpawner) pass through.
    BASE_MAP = {
        "Node": "Node", "Node3D": "Node", "Node2D": "Node",
        "Control": "Node", "Resource": "Node", "RefCounted": "Node",
        "Object": "Node", "CanvasItem": "Node",
        "MeshInstance3D": "Node", "Camera3D": "Node", "Label3D": "Node",
        "Sprite3D": "Node", "Sprite2D": "Node", "Label": "Node",
        "AnimationPlayer": "Node", "Area3D": "Node", "StaticBody3D": "Node",
        "GeometryInstance3D": "Node", "VisualInstance3D": "Node",
        "OmniLight3D": "Node", "DirectionalLight3D": "Node",
    }
    cpp_base = BASE_MAP.get(base, base)
    if base not in BASE_MAP:
        lines.append(f'#include "{class_name_to_filename(base)}.h"')
    lines.append(f"class {cls.class_name} : public {cpp_base} {{")
    lines.append("public:")

    # Constants
    if cls.constants:
        lines.append("\t// ─── Constants ─────────────────────────────────")
        for c in cls.constants:
            val = translate_expr(c.default)
            t = c.cpp_type
            if t in ("bool", "int", "float", "double"):
                lines.append(f"\tstatic constexpr {t} {c.name} = {val};")
            else:
                lines.append(f"\tstatic inline const {t} {c.name} = {val};")
        lines.append("")

    if cls.signals:
        for signal in cls.signals:
            lines.append(f"\tGodotSignal {signal.name};")
    if cls.signals or _CHECKED_GENERATION:
        lines.append(f"\t{cls.class_name}() {{")
        for signal in cls.signals:
            lines.append(f'\t\tregisterSignal("{signal.name}", &{signal.name});')
        if _CHECKED_GENERATION:
            lines.extend(script_method_registrations(cls))
        lines.append("\t}")
        lines.append("")

    def shadows_node_base(v) -> bool:
        # CenterPiece.parent is an exported turntable target, not get_parent().
        # Keep a separate derived field; Node::parent still owns tree ancestry.
        return v.name == "parent" and cls.class_name != "MP_CenterPiece"

    # @export vars
    export_vars = [v for v in cls.vars if v.is_export and not shadows_node_base(v)]
    if export_vars:
        lines.append("\t// ─── @export bindings (set from scene layout) ────")
        for v in export_vars:
            default = coerce_default(v.cpp_type,
                translate_expr(v.default)) if v.default else default_value_for_type(v.cpp_type)
            lines.append("\t" + member_declaration(v.cpp_type, v.name, default) + f"  // @export {v.gd_type}")
        lines.append("")

    # @onready vars
    onready_vars = [v for v in cls.vars if v.is_onready and not shadows_node_base(v)]
    if onready_vars:
        lines.append("\t// ─── @onready node refs (resolved in init) ────────")
        for v in onready_vars:
            path_comment = f'  // $"{v.node_path}"' if v.node_path else ""
            # @onready vars are node references resolved via getNode() → always a
            # pointer (a non-pointer inferred type, e.g. Timer→TimerHandle, is a
            # mis-typed node ref; fall back to Node*).
            t = v.cpp_type if "*" in v.cpp_type or v.cpp_type.startswith("GdArray<") or v.cpp_type == "AudioChannelHandle" else "Node*"
            lines.append(f"\t{t} {v.name} = {default_value_for_type(t)};{path_comment}")
        lines.append("")

    # Regular vars
    regular_vars = [v for v in cls.vars
                    if not v.is_export and not v.is_onready and not shadows_node_base(v)]
    if regular_vars:
        lines.append("\t// ─── Member variables ───────────────────────────")
        for v in regular_vars:
            cpp_type = v.cpp_type
            default = coerce_default(cpp_type,
                translate_expr(v.default)) if v.default else default_value_for_type(cpp_type)
            lines.append("\t" + member_declaration(cpp_type, v.name, default))
        lines.append("")

    # Function declarations
    lines.append("\t// ─── Methods ─────────────────────────────────────")
    for fn in cls.funcs:
        cpp_name = translate_func_name(fn.name)
        params_str = build_params_str(fn.params, include_defaults=True)
        name = translate_func_name(fn.name)
        overridden = any(base == cls.class_name and name in CLASS_ALL_METHODS.get(child, set())
            and (name in CLASS_COROUTINES.get(child, set())) == func_is_coroutine(fn)
            for child, base in CLASS_BASES.items())
        static_kw = "static " if fn.is_static else "virtual " if overridden else ""
        ret = generated_return_type(fn)
        lines.append(f"\t{static_kw}{ret} {cpp_name}({params_str});")

    lines.append("")
    lines.append("private:")
    lines.append(f"\t// TRANSPILER: scene* for node path resolution")
    lines.append("\tclass SceneManager* _scene = nullptr;")
    lines.append("};")
    lines.append("")
    return "\n".join(lines)

def generate_impl(cls: ClassDef, header_name: str) -> str:
    lines: list[str] = []
    src = cls.source_file or "unknown"
    lines.append(IMPL_PREAMBLE.format(source_file=src, header_name=header_name))

    # Pull in every sibling generated header so cross-class member accesses see
    # complete types (the headers only forward-declare each other). #pragma once
    # makes this cheap; self is already included via header_name.
    self_base = class_name_to_filename(Path(cls.source_file).stem)
    siblings = sorted(h for h in GENERATED_HEADERS if h != self_base)
    if siblings:
        lines.append("// Sibling generated classes (complete types for cross-refs)")
        for h in siblings:
            lines.append(f'#include "{h}.h"')
    if cls.class_name == "SaveFileManager":
        lines.append('#include "core/player_state_bridge.h"')
    lines.append("")

    # Dictionary-typed member vars (in scope for every function).
    dict_members = {v.name for v in cls.vars if "unordered_map" in (v.cpp_type or "") or (v.cpp_type or "") == "GdDict"}
    member_names={v.name for v in cls.vars}
    all_bodies="\n".join("\n".join(fn.body_lines) for fn in cls.funcs)
    dict_members.update(name for name in re.findall(r"^\s*(?:self\.)?(\w+)\s*=\s*\w+\.get_var\s*\(",all_bodies,re.M) if name in member_names)
    for fn in cls.funcs:
        global _CUR_LOCAL_TYPES, _CUR_DICT_VARS
        _CUR_LOCAL_TYPES = _infer_local_types(fn, cls.class_name)
        # + this function's Dictionary locals (`var x = {…}` / `:= {}`) and Dictionary params.
        fbody = "\n".join(fn.body_lines)
        dict_locals = set(re.findall(r"^\s*var\s+(\w+)\s*:?=\s*\{", fbody, re.M))
        # FileAccess.get_var() returns a dynamic Variant, whose named dictionary
        # fields use the same subscript semantics as a dictionary literal.
        dict_locals.update(re.findall(r"^\s*var\s+(\w+)\s*:?=\s*\w+\.get_var\s*\(", fbody, re.M))
        dict_locals.update(re.findall(r"^\s*var\s+(\w+)\s*:\s*Dictionary\b", fbody, re.M))
        dict_locals.update(re.findall(r"^\s*var\s+(\w+)\s*=\s*\w+\.duplicate\(", fbody, re.M))
        dict_params = {
            p.name for p in fn.params
            if p.cpp_type in ("GdDict", "std::unordered_map<std::string, Variant>")
            or p.name in ("dict", "packet", "packet_data", "packet_dictionary", "with_dictionary")
        }
        _CUR_DICT_VARS = dict_members | dict_locals | dict_params
        cpp_name = translate_func_name(fn.name)
        params_str = build_params_str(fn.params)
        static_kw = ""  # static only in header, not in impl
        is_coro = func_is_coroutine(fn)
        ret = generated_return_type(fn)
        lines.append(f"{ret} {cls.class_name}::{cpp_name}({params_str}) {{")

        if cls.class_name == "MP_MouseRaycast" and fn.name == "get_selection":
            lines.extend(["\tif (!properties) return;",
                "\tif (OpenBRGlobal.pointer_controls) controller_overriding=false;",
                "\tNode* playerCam=properties->cam ? properties->cam->cam : nullptr;",
                "\tauto start=gd_camera_ray_origin_for(playerCam,mouse);",
                "\tauto end=gd_camera_project_position_for(playerCam,mouse,20000.f);",
                "\tPhysicsRayQueryParameters3D query{start,end};",
                "\tresult=gd_intersect_ray_for_player(&query,properties->user_id);", "}", ""])
            continue

        # Wii U pointer-only backend: navigation overlays cannot replace a ray
        # selected by touch/A. Keep this boundary on regeneration too.
        if cls.class_name in ("MouseRaycast", "MP_MouseRaycast") and fn.name == "get_selection":
            lines.extend(["\tif (OpenBRGlobal.pointer_controls) {",
                          "\t\tcontroller_overriding = false;",
                          "\t}"])
        if cls.class_name in ("MouseRaycast", "MP_MouseRaycast") and fn.name == "GetRaycastOverride":
            lines.append("\tif (OpenBRGlobal.pointer_controls) { controller_overriding = false; return; }")

        # @onready resolution inside init / _ready
        if fn.name in ("_ready", "init", "ready"):
            onready_vars = [v for v in cls.vars if v.is_onready]
            for v in onready_vars:
                t = v.cpp_type
                path = v.node_path
                if path and t == "AnimationPlayerRef*":
                    lines.append(f'\t{v.name} = new AnimationPlayerRef{{this->nodePathFor("{path}")}};')
                elif path and t == "AudioChannelHandle":
                    lines.append(f'\t{v.name} = gd_get_speaker(this->nodePathFor("{path}"));')
                elif path:
                    resolver = "getNode" if t == "Node*" else "getScriptNode"
                    cpp = t if "*" in t else "Node*"
                    lines.append(f'\t{v.name} = static_cast<{cpp}>(this->{resolver}("{path}"));')
                elif v.raw_default:
                    expression = translate_expr(v.raw_default)
                    element = re.fullmatch(r"GdArray<(\w+)\*>", t)
                    if element and element.group(1) != "Node":
                        expression = re.sub(r'this->getNode\(("[^"\n]*")\)',
                            lambda m: f'static_cast<{element.group(1)}*>(this->getScriptNode({m.group(1)}))', expression)
                    lines.append(f'\t{v.name} = {expression};')

        if cls.class_name == "SaveFileManager" and fn.name == "SaveGame":
            lines.extend(["\tcopyPlayerDataToGlobals(roundManager ? roundManager->playerData : nullptr);",
                          "\tif (player_state_bridge::save) player_state_bridge::save();"])
        if cls.class_name == "SaveFileManager" and fn.name == "ClearSave":
            lines.append("\tif (player_state_bridge::clear) player_state_bridge::clear();")
        # Translate body
        result = function_result(fn)
        body_cpp = translate_body(fn.body_lines, base_indent=1, is_coroutine=is_coro,
                                  result_type=result, parameters=fn.params)
        lines.extend(body_cpp)
        if _CHECKED_GENERATION and is_coro:
            lines.append("\tco_return;" if result == "void" else "\tco_return co::cancelled;")
        elif not is_coro and result != "void":
            # GDScript fallthrough yields null; never let a C++ return value be
            # uninitialized when a conditional return was not taken.
            lines.append("\treturn {};")

        lines.append("}")
        lines.append("")

    return "\n".join(lines)

def translate_func_name(name: str) -> str:
    MAP = {
        "_ready":   "init",
        "_process": "update",
        "_input":   "onInput",
        "_unhandled_input": "onUnhandledInput",
        "_physics_process": "physicsUpdate",
        "_exit_tree": "destroy",
        "_notification": "onNotification",
    }
    return MAP.get(name, name)

def _is_const_default(raw: str) -> bool:
    s = raw.strip()
    if not s:
        return False
    if s in ("true", "false", "null", "{}", "[]"):
        return True
    if re.fullmatch(r'-?(?:\d+(?:\.\d+)?|\.\d+)', s):
        return True
    if re.fullmatch(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'', s):
        return True
    if re.match(r'^(?:Vector[234]|Vec[234]|Color)\s*\(', s):
        return True
    return False

def build_params_str(params: list[Param], include_defaults: bool = False) -> str:
    parts = []
    # Only emit defaults when EVERY parameter from the first defaulted one to the end
    # has a safe constant default (C++ forbids non-static member defaults and requires
    # all trailing params after a defaulted one to also have defaults).
    first_def = len(params)
    if include_defaults:
        for idx in range(len(params) - 1, -1, -1):
            if _is_const_default(params[idx].default):
                first_def = idx
            else:
                break
    for idx, p in enumerate(params):
        t = p.cpp_type
        if t == "auto":
            t = "Variant"
        if include_defaults and idx >= first_def:
            d = coerce_default(t, translate_expr(p.default))
            parts.append(f"{t} {p.name} = {d}")
        else:
            parts.append(f"{t} {p.name}")
    return ", ".join(parts)

# ─── Main entry point ────────────────────────────────────────────────────────

def process_file(gd_path: Path, out_dir: Path, strict: bool = False) -> None:
    print(f"  Parsing:    {gd_path.name}")
    cls = parse_file(gd_path)
    if not cls.class_name:
        if strict:
            raise ValueError(f"{gd_path}: could not determine script class")
        print(f"  [WARN] Could not determine class name for {gd_path.name}, skipping.")
        return

    # Output filename derives from the SOURCE file stem (unique per .gd), not the
    # class name — two scripts can share a class→filename mapping (e.g. heaven.gd
    # → class heaven, HeavenManager.gd → class Heaven, both → heaven.h) which would
    # silently overwrite one. Stem-based names are collision-free.
    file_base = class_name_to_filename(gd_path.stem)
    h_name  = f"{file_base}.h"
    cpp_name = f"{file_base}.cpp"

    h_path   = out_dir / h_name
    cpp_path = out_dir / cpp_name

    # Set the receiver-resolution context for the coroutine-detach decision so a
    # bare/`member->` call resolves to the right class's method (not a same-named
    # coroutine in an unrelated class).
    global _CUR_CLASS, _CUR_VARTYPES, _CUR_DICT_VARS, _CUR_LOCAL_TYPES
    _CUR_CLASS = cls.class_name
    _CUR_VARTYPES = CLASS_VAR_TYPES.get(cls.class_name, {})
    if strict:
        for fn in cls.funcs:
            if func_is_coroutine(fn) and function_result(fn) != "void":
                for param in fn.params:
                    if param.cpp_type not in {"bool", "int", "float", "double", "Vec2", "Vec3"}:
                        raise ValueError(f"{gd_path}: {fn.name}: value coroutine parameter {param.name} "
                                         "needs a frame-lifetime adapter")
    _CUR_DICT_VARS = set()       # reset so header gen doesn't see a prior class's dicts
    _CUR_LOCAL_TYPES = {}

    global _CHECKED_GENERATION, _CUR_SIGNALS
    previous = _CHECKED_GENERATION, _CUR_SIGNALS
    try:
        _CHECKED_GENERATION = strict
        _CUR_SIGNALS = {signal.name: len(signal.params) for signal in cls.signals}
        header_src = generate_header(cls)
        impl_src = generate_impl(cls, h_name)
    finally:
        _CHECKED_GENERATION, _CUR_SIGNALS = previous

    if strict:
        losses = [line.strip() for line in impl_src.splitlines() if "// TRANSPILER:" in line]
        if losses:
            raise ValueError(f"{gd_path}: generated unsupported constructs:\n" + "\n".join(losses))

    h_path.write_text(header_src, encoding="utf-8")
    cpp_path.write_text(impl_src, encoding="utf-8")

    func_count = len(cls.funcs)
    var_count  = len(cls.vars)
    print(f"  Generated:  {h_name} + {cpp_name}  ({func_count} funcs, {var_count} vars)")

def collect_coroutines(gd_files) -> None:
    """First pass: record the C++ name of every method that contains `await`."""
    for f in gd_files:
        if Path(f).stem == "test":  # unrelated online leaderboard data dump
            continue
        try:
            c = parse_file(f)
        except Exception as e:  # parsing is best-effort here; emit pass reports real errors
            print(f"  [WARN] coroutine pre-pass failed for {Path(f).name}: {e}")
            continue
        if c.class_name:
            GENERATED_HEADERS.add(class_name_to_filename(Path(f).stem))
        cls_coros: set[str] = CLASS_COROUTINES.setdefault(c.class_name, set())
        cls_all:   set[str] = CLASS_ALL_METHODS.setdefault(c.class_name, set())
        CLASS_CPP_FIELDS[c.class_name] = {v.name: v.cpp_type for v in c.vars}
        CLASS_BASES[c.class_name] = c.extends
        CLASS_CONSTANTS[c.class_name] = {constant.name for constant in c.constants}
        cls_vars:  dict[str, str] = CLASS_VAR_TYPES.setdefault(c.class_name, {})
        for fn in c.funcs:
            cpp_name = translate_func_name(fn.name)
            cls_all.add(cpp_name)
            CLASS_METHOD_RETURNS.setdefault(c.class_name, {})[cpp_name] = function_result(fn)
            if func_is_coroutine(fn):
                COROUTINE_FUNCS.add(cpp_name)
                cls_coros.add(cpp_name)
            # Param types help resolve a call whose receiver is a parameter.
            for p in fn.params:
                base = re.sub(r"\s*\*$", "", p.cpp_type or "")
                if base and re.match(r"^[A-Z]\w*$", base):
                    cls_vars.setdefault(p.name, base)
        # Member vars typed as a pointer to another class let us resolve
        # `member->Method()` receivers (e.g. roundManager->LoadShells()).
        for v in c.vars:
            base = re.sub(r"\s*\*$", "", v.cpp_type or "")
            if base and re.match(r"^[A-Z]\w*$", base):
                cls_vars[v.name] = base
        # Field-name index for member-based type inference.
        fields = CLASS_FIELDS.setdefault(c.class_name, set())
        elems = CLASS_ARRAY_ELEM.setdefault(c.class_name, {})
        for v in c.vars:
            fields.add(v.name)
            MEMBER_TO_CLASSES.setdefault(v.name, set()).add(c.class_name)
            em = re.fullmatch(r"GdArray<(\w+)\*>", v.cpp_type or "")
            if em:
                elems[v.name] = em.group(1)
            if (v.cpp_type or "") == "std::string":
                STRING_MEMBERS.add(v.name)


def check_generated_cpp(stage: Path, published: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    devkit = Path(os.environ.get("DEVKITPRO", "/opt/devkitpro")).resolve()
    ppc = Path(os.environ.get("DEVKITPPC", str(devkit / "devkitPPC"))).resolve()
    env = dict(os.environ, DEVKITPRO=str(devkit), DEVKITPPC=str(ppc))
    options = (
        ppc / "bin/powerpc-eabi-g++", "-fsyntax-only", "-std=gnu++20", "-mcpu=750", "-meabi",
        "-mhard-float", "-D__WIIU__", "-D__WUT__", "-DESPRESSO", "-fno-exceptions", "-fno-jump-tables",
        "-I", stage, "-I", published, "-I", root / "ports/wiiu/src",
        "-I", devkit / "wut/include", "-I", devkit / "portlibs/wiiu/include",
        "-I", devkit / "portlibs/wiiu/include/SDL2", "-I", devkit / "portlibs/ppc/include",
    )
    for unit in sorted(stage.glob("*.cpp")):
        result = subprocess.run([*options, unit], env=env, capture_output=True, text=True, timeout=60)
        if result.returncode:
            raise ValueError(f"PowerPC C++ check failed for {unit.name}\n{result.stderr}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Transpile GDScript (.gd) files to C++ (.h + .cpp) for OpenBR Wii U port"
    )
    parser.add_argument("--input",  help="Single .gd input file")
    parser.add_argument("--outdir", required=True, help="Output directory for .h/.cpp files")
    parser.add_argument("--batch",  help="Directory of .gd files to process in batch")
    parser.add_argument("--extra-batch", action="append", default=[], help="Additional script directories in the same type/coroutine pass")
    parser.add_argument("--only",   nargs="*", help="When using --batch, only these filenames (without .gd)")
    parser.add_argument("--strict", action="store_true",
                        help="Validate source syntax and reject known semantic losses before publishing files")
    parser.add_argument("--check-cpp", action="store_true",
                        help="Syntax-check staged C++ with devkitPPC before publishing (requires --strict)")
    args = parser.parse_args()
    if args.check_cpp and not args.strict:
        parser.error("--check-cpp requires --strict")

    if args.input:
        source = Path(args.input)
        if not source.is_file():
            parser.error(f"script not found: {source}")
        gd_files = emit_files = [source]
    elif args.batch:
        folder = Path(args.batch)
        if not folder.is_dir():
            parser.error(f"not a directory: {folder}")
        gd_files = sorted(folder.glob("*.gd"))
        for extra in args.extra_batch:
            gd_files.extend(sorted(Path(extra).glob("*.gd")))
        emit_files = [file for file in gd_files if not args.only or file.stem in args.only]
    else:
        parser.error("provide --input or --batch")

    if not emit_files:
        parser.error("no scripts selected")
    print(f"[gd_to_cpp_transpiler] Processing {len(emit_files)} file(s)")

    out_dir = Path(args.outdir)
    if args.strict:
        from gdscript_diagnostics import check_scripts
        try:
            diagnostics = check_scripts(emit_files)
            if diagnostics:
                raise ValueError("\n".join(diagnostics))
            collect_coroutines(gd_files)
            # Publish only after all selected scripts pass the checks.
            with tempfile.TemporaryDirectory(prefix="gdscript-strict-") as tmp:
                staging = Path(tmp)
                for file in emit_files:
                    process_file(file, staging, strict=True)
                if args.check_cpp:
                    try:
                        check_generated_cpp(staging, out_dir)
                    except subprocess.TimeoutExpired as error:
                        raise RuntimeError("Timed out checking generated C++ with devkitPPC") from error
                out_dir.mkdir(parents=True, exist_ok=True)
                for generated in sorted(staging.iterdir()):
                    (out_dir / generated.name).write_bytes(generated.read_bytes())
        except (OSError, RuntimeError, ValueError) as error:
            raise SystemExit(str(error)) from error
    else:
        out_dir.mkdir(parents=True, exist_ok=True)
        collect_coroutines(gd_files)
        for file in emit_files:
            process_file(file, out_dir)
    print("[gd_to_cpp_transpiler] Done.")


if __name__ == "__main__":
    main()
