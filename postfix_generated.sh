#!/bin/bash
# Re-applicable post-processing for src/generated after a transpiler regen.
# Fixes residual patterns the transpiler can't resolve without type info
# (name-collision coroutine false-positives, GDScript-await of void funcs).
# Run after: gd_to_cpp_transpiler.py --batch ... --outdir ports/wiiu/src/generated
set -e
GEN="${OPENBR_GENERATED_DIR:-ports/wiiu/src/generated}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

for F in "$GEN"/*.cpp; do
  # Awaited timer without `.timeout` (rare form) -> co::wait
  perl -0pi -e 's/co_await get_tree\(\)->create_timer\(([^)]*)\)/co_await co::wait($1)/g' "$F"
  # Void methods that collide by name with a coroutine elsewhere (CameraShaker.Shake
  # vs TextShaker.Shake) or are GDScript-awaited but synchronous in C++.
  for M in '[\w.>\-]*cameraShaker->Shake\(\)' 'savefile->SaveGame\(\)' 'SceneChanger\.change\([^;]*?\)' \
           'g_app->reloadScene\([^;]*?\)' 'g_app->quit\(\)' 'g_app->setPaused\([^;]*?\)' \
           'OpenBRGlobal\.interact_with\([^;]*?\)'; do
    perl -0pi -e "s/co::detach\\(($M)\\)/\$1/g; s/co_await ($M)/\$1/g" "$F"
  done
  # GDScript NOT-in membership: `X !in Y` -> !gd_in(X, Y)
  perl -0pi -e 's/("(?:[^"\\]|\\.)*"|[A-Za-z_][\w.]*)\s*!in\s+([A-Za-z_][\w.]*(?:->[\w.]+|\[[^\]]*\]|\([^()]*\))*)/!gd_in($1, $2)/g' "$F"
  # GDScript nullable-int null checks -> 0
  perl -0pi -e 's/->endscore != nullptr/->endscore != 0/g; s/->endscore == nullptr/->endscore == 0/g' "$F"
done

# GdArray is a std::vector superset with GDScript Array methods.
for F in "$GEN"/*.cpp "$GEN"/*.h; do perl -0pi -e 's/std::vector</GdArray</g' "$F"; done

# inline-if-then-block-else brace fix (indent-aware): a `} else {` at the
# same indent as a preceding inline `if (...) stmt;` drops the spurious `}`.
for F in "$GEN"/*.cpp; do
  perl -0pi -e 's/^(\t*)(if \([^\n]*\)[^\n{}]*;)\n\1\} else \{/$1$2\n$1else {/mg' "$F"
done

# connect("signal", MethodName): a bare member-function reference can't be passed
# as a value — wrap it in a lambda. Done here (not in the transpiler) so the
# `[this]{…}` capture isn't mangled by the array-literal pass.
for F in "$GEN"/*.cpp; do
  perl -0pi -e 's/(->|\.)connect\(\s*"gui_focus_changed"\s*,\s*(_on_focus_changed)\s*\)/$1connect("gui_focus_changed", [this](Node* c){ $2(c); })/g' "$F"
  perl -0pi -e 's/(->|\.)connect\(\s*("(?:[^"\\]|\\.)*")\s*,\s*([A-Za-z_]\w*)\s*\)/$1connect($2, [this]{ $3(); })/g' "$F"
  # signal.connect(MethodName) — no-string modern form; PascalCase arg = a method.
  perl -0pi -e 's/(->|\.)connect\(\s*([A-Z]\w*)\s*\)/$1connect([this]{ $2(); })/g' "$F"
done

# get_parent()/get_children() on a receiver mis-maps to `recv->this->...`.
for F in "$GEN"/*.cpp; do perl -0pi -e 's/->this->parent/->parent/g; s/->this->children/->children/g; s/->this->addChild/->addChild/g; s/->this->queueFree/->queueFree/g' "$F"; done

# Node property aliases: modulate->modulateColor, transform.origin->position.
for F in "$GEN"/*.cpp; do perl -0pi -e 's/->modulate\b/->modulateColor/g; s/->transform->origin/->position/g; s/\.transform->origin/.position/g' "$F"; done
# Bare `modulate` (implicit self, a Node subclass) → inherited modulateColor.
for F in "$GEN"/*.cpp; do perl -0pi -e 's/(?<![\w.>])modulate\b/modulateColor/g' "$F"; done

# A Vector2 assigned to a Node3D transform (Vec3) field — promote to Vector3.
# Scale keeps z = 1 (identity), position/rotation z = 0. (Godot 2D-in-3D UI paths.)
for F in "$GEN"/*.cpp; do
  perl -0pi -e 's/(->scale\s*=\s*)Vector2\(([^()]*)\)/${1}Vector3($2, 1)/g;
                s/(->(?:position|rotation_degrees)\s*=\s*)Vector2\(([^()]*)\)/${1}Vector3($2, 0)/g' "$F"
done

# GDScript String.replace(a,b) chains: `s->replace(a,b)->replace(c,d)` → nested
# gd_replace(gd_replace(s,a,b),c,d). Applied innermost-first until none remain; the
# receiver may itself be a gd_replace(...) (balanced via the recursive (?1)).
for F in "$GEN"/*.cpp; do
  perl -0pi -e '1 while s/((?:[A-Za-z_]\w*|gd_replace\((?:[^()]++|(?1))*\)))->replace\((\s*"(?:[^"\\]|\\.)*"|'"'"'(?:[^'"'"'\\]|\\.)*'"'"')\s*,\s*("(?:[^"\\]|\\.)*"|'"'"'(?:[^'"'"'\\]|\\.)*'"'"')\s*\)/gd_replace($1, $2, $3)/g' "$F"
done

# String .to_upper()/.to_lower() on a member chain: std::string has no such
# method, so route through the gd_* free helpers (a Variant receiver converts to
# string implicitly, so this is safe for both).
RCV='[A-Za-z_]\w*(?:(?:->|\.)\w+|\[[^][]*\]|\([^()]*\))*'
for F in "$GEN"/*.cpp; do
  perl -0pi -e "s/($RCV)->to_upper\\(\\)/gd_to_upper(\$1)/g; s/($RCV)->to_lower\\(\\)/gd_to_lower(\$1)/g; s/($RCV)->left\\(([^()]*)\\)/gd_left(\$1, \$2)/g; s/($RCV)->right\\(([^()]*)\\)/gd_right(\$1, \$2)/g" "$F"
done

# GDScript `fmt % [args]` became `fmt % {args}` (array-literal pass); a brace-init
# can't be an operator operand, so name the temporary: `% {…}` -> `% GdFmtArgs{…}`.
for F in "$GEN"/*.cpp; do perl -0pi -e 's/%\s*\{([^{}]*)\}/% GdFmtArgs{$1}/g' "$F"; done

# The leaderboard data-dump class isn't part of the single-player dealer room.
# Remove it AND the `#include "test.h"` lines the cross-class header pass emits.
rm -f "$GEN"/test.h "$GEN"/test.cpp
for F in "$GEN"/*.cpp "$GEN"/*.h; do perl -ni -e 'print unless /^#include "test\.h"\s*$/' "$F"; done
# Keep the hand-maintained working global_variables (main.cpp includes it).
if [ -f backups/pre-translation-2026-06-02/src/generated/global_variables.h ]; then
  cp backups/pre-translation-2026-06-02/src/generated/global_variables.h "$GEN"/global_variables.h
  cp backups/pre-translation-2026-06-02/src/generated/global_variables.cpp "$GEN"/global_variables.cpp 2>/dev/null || true
fi

# ── Migration gate (per-system flip seams) ────────────────────────────────────
# While the signature machine runs translated but the ROUND FLOW is still the
# hand-written game, Signature::ReturnToMainBatch must not start the translated
# round. gd_round_flow_migrated() (declared in godot_compat.h, defined in
# main.cpp) flips when the round flow migrates. Idempotent.
perl -0pi -e 's/(?<!gd_round_flow_migrated\(\)\) )co::detach\(roundManager->MainBatchSetup\(false\)\);/if (gd_round_flow_migrated()) co::detach(roundManager->MainBatchSetup(false));/g' "$GEN"/signature_manager.cpp

# The optional custom-match scene script is not instantiated by the native
# single-player host. Its absent override means the authored round health applies.
perl -0pi -e 's/!OpenBRGlobal\.is_multiplayer && (?!OpenBRGlobal\.main &&)OpenBRGlobal\.main->starting_health/!OpenBRGlobal.is_multiplayer && OpenBRGlobal.main && OpenBRGlobal.main->starting_health/g' "$GEN"/health_counter.cpp
# In single-player, HealthCounter.mp is optional (null); do not return before ClearDisplay().
perl -0pi -e 's/if \(!mp\) \{ WHBLogPrintf\("\[Script error\] HealthCounter: null mp"\); return; \} mp->health_counter = self;/if (mp) { mp->health_counter = self; }/g' "$GEN"/health_counter.cpp

# Ensure dual-screen briefcase TP playback mirrors the FP clip so shared briefcase visibility does not hide FP.
perl -0pi -e 's/i->briefcase_manager->animator_thirdperson->play\("receive briefcase third person"\)/i->briefcase_manager->animator_thirdperson->playMirrored(i->briefcase_manager->animator_firstperson, "receive briefcase third person")/g' "$GEN"/m_p__win_manager.cpp

# Ensure dual-screen MP intro tracks each player's authored socket camera clip after the hatch split.
perl -0pi -e 's/(void MP_Intro::SwapCamera\(\) \{\n)(?!\tGlobalSteam\.intro_split_active)/${1}\tGlobalSteam.intro_split_active = false;\n/g' "$GEN"/m_p__intro_manager.cpp
perl -0pi -e 's/(co::Task MP_Intro::StartIntroSequence\(\) \{\n)(?!\tGlobalSteam\.intro_split_active)/${1}\tGlobalSteam.intro_split_active = false;\n/g' "$GEN"/m_p__intro_manager.cpp
perl -0pi -e 's/animator_intro->play\("global intro socket " \+ gd_str\(intermed->intermed_properties->socket_number\)\);/int tvIntroSocket = intermed->intermed_properties->socket_number;\n\tif (GlobalSteam.local_dual_screen \&\& GlobalSteam.local_player_props[0]) {\n\t\ttvIntroSocket = static_cast<MP_UserInstanceProperties*>(GlobalSteam.local_player_props[0])->socket_number;\n\t}\n\tanimator_intro->play("global intro socket " + gd_str(tvIntroSocket));\n\tGlobalSteam.intro_animator_path = animator_intro->path;\n\tGlobalSteam.intro_split_active = GlobalSteam.local_dual_screen;/g' "$GEN"/m_p__intro_manager.cpp

# Resolve MP_MainHandInstance L/R hand parents & animators via getNode() (scriptHost-safe and independent of layout child order).
perl -0pi -e 's/parent_R = \(root->children\.size\(\) > 0\) \? root->get_child\(0\) : nullptr;\n\tparent_L = \(root->children\.size\(\) > 1\) \? root->get_child\(1\) : nullptr;\n\tanimator_R = \(parent_R && parent_R->children\.size\(\) > 1\) \? gd_as_anim_player\(gd_node\(parent_R->get_child\(1\)\)\) : nullptr;\n\tanimator_L = \(parent_L && parent_L->children\.size\(\) > 1\) \? gd_as_anim_player\(gd_node\(parent_L->get_child\(1\)\)\) : nullptr;/parent_R = root->getNode("main hand instance_R");\n\tif (!parent_R && root->get_child_count() > 0) parent_R = root->get_child(0);\n\tparent_L = root->getNode("main hand instance_L");\n\tif (!parent_L && root->get_child_count() > 1) parent_L = root->get_child(1);\n\tNode* animNodeR = parent_R ? parent_R->getNode("animator_R") : nullptr;\n\tif (!animNodeR && parent_R && parent_R->get_child_count() > 1) animNodeR = parent_R->get_child(1);\n\tNode* animNodeL = parent_L ? parent_L->getNode("animator_L") : nullptr;\n\tif (!animNodeL && parent_L && parent_L->get_child_count() > 1) animNodeL = parent_L->get_child(1);\n\tanimator_R = animNodeR ? gd_as_anim_player(gd_node(animNodeR)) : nullptr;\n\tanimator_L = animNodeL ? gd_as_anim_player(gd_node(animNodeL)) : nullptr;/g' "$GEN"/m_p__main_hand_instance.cpp

OPENBR_GENERATED_DIR="$GEN" "${OPENBR_PYTHON:-python3}" "$SCRIPT_DIR/fix_local_mp_hover.py"
echo "[postfix] done"
