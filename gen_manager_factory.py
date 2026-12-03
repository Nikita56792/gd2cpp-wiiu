#!/usr/bin/env python3
"""Generate ports/wiiu/src/scene/manager_factory.{h,cpp}.

Phase 3 instantiation foundation: maps a script stem (e.g. "round_manager") to a
freshly-constructed translated manager object plus lifecycle thunks. Lifecycle is
dispatched by return type at compile time (runLifecycle), so coroutine init()/
onInput() (co::Task) and plain void ones are both handled without Node virtuals.

The factory only references classes that are actually linked (the
INTEGRATED_GENERATED_SOURCES list in ports/wiiu/CMakeLists.txt), so it never
introduces undefined symbols. Nothing calls the factory yet — it is the safe,
additive base for the manager runtime.

Run:  python3 tools/wiiu_port/gen_manager_factory.py
"""
from __future__ import annotations
import re
import sys
from pathlib import Path

# Raw-Resource @export pointer types (bound "raw" in the layout, not scene nodes). They
# are default-constructed so managers get a non-null handle. Must be complete (have a
# definition reachable from the generated headers) and default-constructible.
# AudioStream is NOT here: audio binds carry a real asset path and go through
# ExportBinder::audioStream/audioArray instead.
RESOURCE_STRUCTS = {
    "StandardMaterial3D", "PackedScene", "Curve",
}

ROOT = Path(__file__).resolve().parents[2]
CMAKE = ROOT / "ports/wiiu/CMakeLists.txt"
GEN_DIR = ROOT / "ports/wiiu/src/generated"
OUT_H = ROOT / "ports/wiiu/src/scene/manager_factory.h"
OUT_CPP = ROOT / "ports/wiiu/src/scene/manager_factory.cpp"


def integrated_stems() -> list[str]:
    text = CMAKE.read_text()
    m = re.search(r"set\(INTEGRATED_GENERATED_SOURCES(.*?)\n\)", text, re.S)
    if not m:
        sys.exit("[gen_manager_factory] INTEGRATED_GENERATED_SOURCES not found")
    return list(dict.fromkeys([Path(p).stem for p in re.findall(r"src/generated/([\w]+)\.cpp", m.group(1))] + ["save_file_manager", "controller_manager"]))


def primary_class(stem: str) -> tuple[str, set[str]] | None:
    """Return (class_name, {lifecycle methods present}) for a generated header."""
    h = GEN_DIR / f"{stem}.h"
    if not h.exists():
        return None
    src = h.read_text()
    # The primary class is the one whose snake_case matches the file stem; fall back
    # to the first `class X : public Node`.
    classes = re.findall(r"^class (\w+)\s*:\s*public \w+\b", src, re.M)
    if not classes:
        return None

    def snake(name: str) -> str:
        return re.sub(r"([A-Z])", r"_\1", name).lstrip("_").lower()
    cls = next((c for c in classes if snake(c) == stem), classes[0])

    # Which lifecycle methods this class declares (void or co::Task return).
    body = src
    methods = set()
    for meth, pat in (
        ("init",             r"\b(?:void|co::(?:Checked)?Task)\s+init\s*\("),
        ("update",           r"\b(?:void|co::(?:Checked)?Task)\s+update\s*\(\s*float"),
        ("physicsUpdate",    r"\b(?:void|co::(?:Checked)?Task)\s+physicsUpdate\s*\(\s*float"),
        ("onInput",          r"\b(?:void|co::(?:Checked)?Task)\s+onInput\s*\(\s*InputEvent"),
        ("onUnhandledInput", r"\b(?:void|co::(?:Checked)?Task)\s+onUnhandledInput\s*\(\s*InputEvent"),
    ):
        if re.search(pat, body):
            methods.add(meth)
    return cls, methods


def export_bindings(stem: str, cls: str) -> list[str]:
    """C++ lines that bind each `@export` member of `cls` from the layout, via the
    ExportBinder interface (so this file needs neither SceneManager nor main.cpp's
    resolvers). Field type → resolver: pointer=node, GdArray<X*>=node_array,
    bool/float/int/string=value."""
    h = (GEN_DIR / f"{stem}.h").read_text()
    out: list[str] = []
    base = re.search(rf"class {re.escape(cls)}\s*:\s*public (\w+)", h)
    if base and base.group(1) != "Node":
        base_stem = re.sub(r"([A-Z])", r"_\1", base.group(1)).lstrip("_").lower()
        out.append(f'        bindManagerExports("{base_stem}", obj, b);')
    # `  Type field = default;  // @export <gd_type>`
    for m in re.finditer(r"^\t([^\n=;]+?)\s+(\w+)\s*=.*?;\s*//\s*@export", h, re.M):
        ctype, field = m.group(1).strip().rstrip("&"), m.group(2)
        arr = re.fullmatch(r"GdArray<(\w+)\s*\*>", ctype)
        varr = re.fullmatch(r"GdArray<\s*([\w:]+)\s*>", ctype)
        if arr:
            elem = arr.group(1)
            if elem == "AudioStream":
                # Real sounds: audio binds carry converted asset paths; node_array binds
                # (speaker arrays) get one default per element so indexing stays valid.
                out.append(f'        for (AudioStream* s : b.audioArray("{field}")) o->{field}.push_back(s);')
            elif elem == "CompressedTexture2D":
                out.append(f'        for (auto* texture : b.textureArray("{field}")) o->{field}.push_back(texture);')
            elif elem in RESOURCE_STRUCTS:
                # Array of raw Resource structs (NOT scene nodes). Node-casting each would
                # store garbage; but managers INDEX these arrays (e.g. soundArray[3]), so
                # the SIZE must match. Push one default-constructed resource per bound
                # element — indexing returns a valid (silent/blank) default, no crash.
                # TODO: load the real resource data for 1:1 fidelity.
                out.append(f'        for (Node* n : b.nodeArray("{field}")) {{ (void)n; o->{field}.push_back(new {elem}()); }}')
            elif elem == "Node":
                out.append(f'        for (Node* n : b.sceneNodeArray("{field}")) o->{field}.push_back(n);')
            elif elem == "AnimationPlayerRef":
                out.append(f'        for (Node* n : b.sceneNodeArray("{field}")) o->{field}.push_back(gd_as_anim_player(n, b.autoplayRuntime()));')
            elif elem == "PlayerData":
                out.append(f'        /* {field}: {elem} array — left empty (TODO) */')
            else:
                # Scene nodes / manager objects (node_array binds) or constructed
                # custom-script Resources (res_array binds) — nodeArray serves both.
                out.append(f'        for (Node* n : b.nodeArray("{field}")) o->{field}.push_back(({elem}*)n);')
        elif varr and varr.group(1) == "AudioChannelHandle":
            out.append(f'        for (int handle : b.speakerArray("{field}")) o->{field}.push_back(handle);')
        elif varr and varr.group(1) == "std::string":
            out.append(f'        for (const std::string& s : b.strArray("{field}")) o->{field}.push_back(s);')
        elif varr and varr.group(1) == "bool":
            out.append(f'        for (int v : b.boolArray("{field}")) o->{field}.push_back(v != 0);')
        elif varr and varr.group(1) in ("int", "float", "double"):
            elem = varr.group(1)
            out.append(f'        for (float v : b.numberArray("{field}")) o->{field}.push_back(({elem})v);')
        elif varr and varr.group(1) == "Vec3":
            out.append(f'        for (const Vec3& v : b.vec3Array("{field}")) o->{field}.push_back(v);')
        elif ctype.replace(" ", "") == "CompressedTexture2D*":
            out.append(f'        o->{field} = b.texture("{field}");')
        elif ctype.replace(" ", "") == "StandardMaterial3D*":
            out.append(f'        o->{field} = b.material("{field}");')
        elif ctype.replace(" ", "") == "Environment*":
            out.append(f'        if (Node* n = b.sceneNode("{field}")) o->{field} = n->environment;')
        elif ctype.replace(" ", "") == "PackedScene*":
            out.append(f'        o->{field} = b.packedScene("{field}");')
        elif ctype.replace(" ", "") == "AudioStream*":
            # Real sound when the layout has an audio bind; silent default otherwise.
            out.append(f'        o->{field} = b.audioStream("{field}");')
        elif ctype == "AudioChannelHandle":
            # Node bind to an AudioStreamPlayer -> the runtime speaker created for
            # that scene node (stream/volume/pitch already applied). 0 = no-op.
            out.append(f'        o->{field} = b.speaker("{field}");')
        elif ctype.replace(" ", "") == "AnimationPlayerRef*":
            # AnimationPlayerRef is a path-wrapper struct (NOT a Node) that forwards to
            # g_autoplay (or a prefab's private AutoplayRuntime) by scene path.
            out.append(f'        o->{field} = new AnimationPlayerRef{{ b.nodePath("{field}"), b.sceneNode("{field}") ? b.sceneNode("{field}")->parent : nullptr, b.autoplayRuntime() }};')
        elif ctype.replace(" ", "") == "PlayerData*":
            # PlayerData is the shared player-state Resource (bound "raw" in the layout,
            # not a node) — point every manager at the one shared instance.
            out.append(f'        o->{field} = b.playerData();')
        elif ctype.replace(" ", "").rstrip("*") in RESOURCE_STRUCTS:
            # Raw Resource @exports (bound "raw" SubResource/ExtResource, not nodes) — give
            # a default-constructed instance so the manager has a non-null handle instead
            # of crashing. TODO: load the real resource data for 1:1 fidelity.
            base = ctype.replace(" ", "").rstrip("*")
            out.append(f'        o->{field} = new {base}();')
        elif ctype == "Node*":
            out.append(f'        o->{field} = b.sceneNode("{field}");')
        elif ctype.endswith("*"):
            # Scene node / manager object (node bind) or a constructed custom-script
            # Resource (res bind) — node() serves both, never null (sentinel).
            out.append(f'        if (Node* n = b.node("{field}")) o->{field} = ({ctype})n;')
        elif ctype == "bool":
            out.append(f'        o->{field} = b.boolean("{field}", o->{field});')
        elif ctype in ("float", "double"):
            out.append(f'        o->{field} = ({ctype})b.number("{field}", o->{field});')
        elif ctype == "int":
            out.append(f'        o->{field} = (int)b.number("{field}", o->{field});')
        elif ctype == "std::string":
            out.append(f'        o->{field} = b.str("{field}", o->{field});')
        elif ctype == "Color":
            out.append(f'        o->{field} = b.color("{field}", o->{field});')
        elif ctype == "Vec3":
            out.append(f'        o->{field} = b.vec3("{field}", o->{field});')
        elif ctype == "Vec2":
            out.append(f'        o->{field} = b.vec2("{field}", o->{field});')
        # other @export types (handles, materials) bound at the behaviour phase.
    return out


def main() -> None:
    stems = integrated_stems()
    entries: list[tuple[str, str, set[str]]] = []   # (stem, class, methods)
    for stem in stems:
        info = primary_class(stem)
        if info:
            entries.append((stem, info[0], info[1]))
    entries.sort()

    includes = "\n".join(f'#include "generated/{s}.h"' for s, _, _ in entries)

    cases = []
    for stem, cls, methods in entries:
        lines = [f'    if (stem == "{stem}") {{',
                 f'        auto* o = new {cls}();',
                 f'        o->scriptClass = "{cls}";   // godot_is_type discrimination tag',
                 f'        ManagerInstance* m = new ManagerInstance{{o, "{stem}"}};']
        if "init" in methods:
            lines.append('        m->init = [o]{ runtime_owner::Guard owner(o->lifetime); runLifecycle([o]{ return o->init(); }); };')
        if "update" in methods:
            lines.append('        m->update = [o](float dt){ runtime_owner::Guard owner(o->lifetime); runLifecycle([o, dt]{ return o->update(dt); }); };')
        if "physicsUpdate" in methods:
            lines.append('        m->physicsUpdate = [o](float dt){ runtime_owner::Guard owner(o->lifetime); runLifecycle([o, dt]{ return o->physicsUpdate(dt); }); };')
        if "onInput" in methods:
            lines.append('        m->onInput = [o](InputEvent* e){ runtime_owner::Guard owner(o->lifetime); runLifecycle([o, e]{ return o->onInput(e); }); };')
        if "onUnhandledInput" in methods:
            lines.append('        m->onUnhandledInput = [o](InputEvent* e){ runtime_owner::Guard owner(o->lifetime); runLifecycle([o, e]{ return o->onUnhandledInput(e); }); };')
        lines.append('        return m;')
        lines.append('    }')
        cases.append("\n".join(lines))

    bind_cases = []
    for stem, cls, _methods in entries:
        binds = export_bindings(stem, cls)
        if not binds:
            continue
        bind_cases.append(
            f'    if (stem == "{stem}") {{\n'
            f'        auto* o = static_cast<{cls}*>(obj);\n'
            + "\n".join(binds) + "\n"
            f'        return;\n    }}')

    # Animation method tracks belong to the source managers, not a second
    # hand-written switch in main.cpp. Generate dispatch for the complete scene.
    method_cases = []
    for stem, cls, _ in entries:
        header = (GEN_DIR / f"{stem}.h").read_text()
        methods = re.findall(r'^\t(?:void|co::(?:Checked)?Task)\s+(\w+)\(\);', header, re.M)
        if not methods: continue
        lines = [f'    if (stem == "{stem}") {{', f'        auto* o = static_cast<{cls}*>(obj);']
        for name in methods:
            lines.append(f'        if (method == "{name}") {{ runLifecycle([o] {{ return o->{name}(); }}); return true; }}')
        lines.append('    }')
        method_cases.append("\n".join(lines))

    OUT_H.write_text(f"""// AUTO-GENERATED by tools/wiiu_port/gen_manager_factory.py — do not edit.
// Phase 3 instantiation foundation: script stem -> translated manager + lifecycle.
#pragma once
#include <string>
#include <functional>
#include <vector>
#include "scene/node.h"

struct InputEvent;
class PlayerData;    // shared player-state Resource (ExportBinder::playerData())
class AutoplayRuntime;
struct AudioStream;  // preloaded sound resource (audio/ax_audio_engine.h)

// One instantiated translated manager plus its lifecycle thunks. A thunk is empty
// if the class doesn't define that callback. Lifecycle is dispatched by return type
// (coroutine init()/onInput() are co::detach()'d) inside the thunk.
struct ManagerInstance {{
    Node*       obj = nullptr;
    std::string scriptStem;
    std::function<void()>            init;
    std::function<void(float)>       update;
    std::function<void(float)>       physicsUpdate;
    std::function<void(InputEvent*)> onInput;
    std::function<void(InputEvent*)> onUnhandledInput;
}};

// Resolves a manager's @export field from the layout. Implemented in main.cpp
// (wraps resolveManager*Binding + the scene), so this generated file needs neither
// SceneManager nor those resolvers directly. node()/nodeArray() also serve custom-
// script Resource binds (layout kinds res/res_array): the impl constructs the
// translated Resource class, applies its resource_prop records through this same
// interface, and returns the object (shared per sub_resource id).
struct ExportBinder {{
    virtual ~ExportBinder() = default;
    virtual Node*               node(const std::string& field) = 0;
    virtual Node* sceneNode(const std::string& field) = 0;
    virtual std::vector<Node*> sceneNodeArray(const std::string& field) = 0;
    virtual std::vector<Node*>  nodeArray(const std::string& field) = 0;
    virtual std::string         nodePath(const std::string& field) = 0;  // absolute scene path of a node bind
    virtual CompressedTexture2D* texture(const std::string& field) = 0;
    virtual std::vector<CompressedTexture2D*> textureArray(const std::string& field) = 0;
    virtual StandardMaterial3D* material(const std::string& field) = 0;
    virtual PackedScene*        packedScene(const std::string& field) = 0;
    virtual PlayerData*         playerData() = 0;                         // the shared player-state Resource
    virtual bool                boolean(const std::string& field, bool def) = 0;
    virtual float               number(const std::string& field, float def) = 0;
    virtual std::string         str(const std::string& field, const std::string& def) = 0;
    virtual AudioStream*                 audioStream(const std::string& field) = 0;  // audio bind -> real path; else silent default (never null)
    virtual std::vector<AudioStream*>    audioArray(const std::string& field) = 0;   // audio_array -> real; node_array -> defaults (size-match)
    virtual std::vector<int>             speakerArray(const std::string& field) = 0;
    virtual int                          speaker(const std::string& field) = 0;      // node bind to an AudioStreamPlayer -> runtime AudioChannelHandle (0 = null speaker)
    virtual std::vector<std::string>     strArray(const std::string& field) = 0;
    virtual std::vector<int>             boolArray(const std::string& field) = 0;    // 0/1 flags
    virtual std::vector<float>           numberArray(const std::string& field) = 0;
    virtual std::vector<Vec3>            vec3Array(const std::string& field) = 0;
    virtual Vec3                         vec3(const std::string& field, const Vec3& def) = 0;
    virtual Vec2                         vec2(const std::string& field, const Vec2& def) = 0;
    virtual Color                        color(const std::string& field, const Color& def) = 0;
    virtual AutoplayRuntime*             autoplayRuntime() {{ return nullptr; }}
}};

// Construct the manager for a layout script stem (e.g. "round_manager"); nullptr if
// the stem is not an integrated translated manager.
ManagerInstance* createManagerForScript(const std::string& stem);

// Bind the manager's @export fields from the layout (call after createManagerForScript,
// before init()). No-op for stems with no bindable @exports.
void bindManagerExports(const std::string& stem, Node* obj, ExportBinder& b);
bool invokeManagerMethod(const std::string& stem, Node* obj, const std::string& method);
""")

    OUT_CPP.write_text(f"""// AUTO-GENERATED by tools/wiiu_port/gen_manager_factory.py — do not edit.
#include "scene/manager_factory.h"
#include "core/co_task.h"          // co::Task / co::detach
#include "core/timer_queue.h"      // InputEvent
#include <type_traits>

// All integrated translated manager headers (so `new ClassName()` is available).
{includes}

// Start coroutine lifecycle methods and invoke ordinary methods directly.
template <typename F>
static inline void runLifecycle(F&& f) {{
    if constexpr (co::is_task_v<decltype(f())>) co::detach(f());
    else f();
}}

ManagerInstance* createManagerForScript(const std::string& stem) {{
{chr(10).join(cases)}
    return nullptr;
}}

#include <vector>
void bindManagerExports(const std::string& stem, Node* obj, ExportBinder& b) {{
    (void)obj; (void)b;
{chr(10).join(bind_cases)}
}}

bool invokeManagerMethod(const std::string& stem, Node* obj, const std::string& method) {{
    if (!obj) return false;
    runtime_owner::Guard owner(obj->lifetime);
{chr(10).join(method_cases)}
    return false;
}}
""")
    print(f"[gen_manager_factory] {len(entries)} managers -> {OUT_CPP.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
