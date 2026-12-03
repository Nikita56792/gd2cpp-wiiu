#include "checked_signal_fixture.h"
#include "legacy_signal_fixture.h"
#include "fixture_layout.h"
#include "scene/scene_signal_bindings.h"

#include <cassert>
#include <sstream>
#include <whb/log.h>
#include <whb/log_cafe.h>
#include <whb/log_console.h>
#include <whb/proc.h>

AutoplayRuntime* g_autoplay = nullptr;
TimerQueue* g_timers = nullptr;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }

int main() {
    WHBProcInit();
    WHBLogCafeInit();
    const bool console = WHBLogConsoleInit();
    WHBLogPrint("WIIU_SCENE_SIGNAL begin");

    TimerQueue timers;
    g_timers = &timers;
    CheckedSignalFixture root;
    content::SceneLayout layout;
    std::istringstream input(kFixtureLayout);
    std::string error;
    if (!content::loadSceneLayout(input, layout, error)) {
        WHBLogPrintf("WIIU_SCENE_SIGNAL layout error: %s", error.c_str());
        assert(false);
    }
    assert(layout.signalConnections.size() == 3);

    SceneSignalBindings bindings;
    const bool bound = bindings.bind(layout.signalConnections,
        [&](const std::string& path, const std::string& name) -> GodotSignal* {
            return path == "." ? root.declaredSignal(name) : nullptr;
        },
        [&](const std::string& path) -> Node* { return path == "." ? &root : nullptr; },
        [](const std::string& message) { WHBLogPrintf("WIIU_SCENE_SIGNAL %s", message.c_str()); });
    assert(bound);
    WHBLogPrint("WIIU_SCENE_SIGNAL layout + binding PASS");

    co::detach(root.begin());
    assert(root.observed == 0);
    root.emit_signal("step", 7);
    assert(root.observed == 8);
    root.emit_signal("step", 11);
    assert(root.deferred_observed == 0);
    deferred_calls::flush();
    assert(root.deferred_observed == 15);
    WHBLogPrint("WIIU_SCENE_SIGNAL deferred trace 0,15 PASS");
    timers.update(0.1f);
    assert(root.observed == 10);
    root.emit_signal("step", 7);
    assert(root.observed == 10);
    WHBLogPrint("WIIU_SCENE_SIGNAL generated handler, await and one-shot PASS");

    co::detach(root.collect_values());
    assert(root.capture_stage == 0);
    root.emit_signal("sampled", 42);
    assert(root.capture_stage == 1);
    root.emit_signal("sampled", 99);
    assert(root.capture_stage == 2);
    frame_events::process.emit();
    assert(root.capture_stage == 3);
    WHBLogPrint("WIIU_SCENE_SIGNAL value trace 0,1,2,3 PASS");

    co::detach(root.collect_pair());
    root.emit_signal("pair_ready", 17, "pair");
    assert(root.capture_stage == 4);
    WHBLogPrint("WIIU_SCENE_SIGNAL signal arguments PASS");

    co::detach(root.wait_pause_sensitive());
    co::detach(root.wait_always());
    assert(root.timer_stage == 0);
    timers.update(0.f, 0.f, true);
    assert(root.timer_stage == 2);
    timers.update(0.f, 0.f, false);
    assert(root.timer_stage == 3);
    WHBLogPrint("WIIU_SCENE_SIGNAL paused timer trace 0,2,3 PASS");

    LegacySignalFixture origin;
    LegacySignalFixture legacy;
    legacy.source = &origin;
    co::detach(legacy.run());
    assert(legacy.observed == 0);
    origin.step.emit();
    origin.step.emit();
    assert(legacy.observed == 1);
    legacy.step.emit();
    assert(legacy.observed == 2);
    WHBLogPrint("WIIU_SCENE_SIGNAL legacy translated awaits PASS");

    g_timers = nullptr;
    WHBLogPrint("WIIU_SCENE_SIGNAL ALL PASS");
    if (console) {
        while (WHBProcIsRunning()) WHBLogConsoleDraw();
        WHBLogConsoleFree();
    }
    WHBLogCafeDeinit();
    WHBProcShutdown();
}
