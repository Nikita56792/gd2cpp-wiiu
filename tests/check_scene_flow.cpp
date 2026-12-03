#include "calibration_scene.h"
#include "calibration_report.h"
#include "fixture_flow_data.h"
#include "core/app_controller.h"
#include "scene/scene_signal_bindings.h"

#include <cassert>
#include <cmath>
#include <sstream>
#include <whb/log.h>
#include <whb/log_cafe.h>
#include <whb/log_console.h>
#include <whb/proc.h>

AppController* g_app = nullptr;
AutoplayRuntime* g_autoplay = nullptr;
TimerQueue* g_timers = nullptr;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }

namespace {

void check(bool ok, const char* checkpoint) {
    WHBLogPrintf("WIIU_SCENE_FLOW %s %s", checkpoint, ok ? "PASS" : "FAIL");
    assert(ok);
}

void require(bool ok, const char* operation) {
    if (ok) return;
    WHBLogPrintf("WIIU_SCENE_FLOW_SETUP %s FAIL", operation);
    assert(ok);
}

content::SceneLayout readLayout(const char* text) {
    content::SceneLayout layout;
    std::istringstream input(text);
    std::string error;
    if (!content::loadSceneLayout(input, layout, error)) {
        WHBLogPrint(error.c_str());
        assert(false);
    }
    return layout;
}

Node* addFixtureNode(Node& root, const std::string& name, bool visible) {
    if (name == "." || name == root.name) return &root;
    // The test scene contains only direct children.
    assert(name.find('/') == std::string::npos);
    auto node = std::make_unique<Node>();
    node->name = name;
    node->setVisible(visible);
    Node* result = node.get();
    root.addChild(std::move(node));
    return result;
}

void populate(Node& root, const content::SceneLayout& layout, const std::string& name) {
    root.name = name;
    for (const auto& item : layout.genericNodes) addFixtureNode(root, item.path, item.visible);
    for (const auto& item : layout.nodes) {
        auto* node = addFixtureNode(root, item.path, item.visible);
        node->setLocalTransformMatrix(content::transform3DToMat4(item.transform));
    }
}

void exercise() {
    TimerQueue timers;
    AppController app;
    AutoplayRuntime animations;
    g_app = &app;
    g_autoplay = &animations;
    g_timers = &timers;

    std::string route;
    app.onSceneChange = [&](const auto& target) { route = target; };
    animations.onMethodError = [](const auto& error) { WHBLogPrint(error.c_str()); assert(false); };

    WHBLogPrint("WIIU_SCENE_FLOW_SETUP construct source");
    auto source = std::make_unique<CalibrationScene>();
    WHBLogPrint("WIIU_SCENE_FLOW_SETUP read layout");
    const auto sourceLayout = readLayout(kCalibrationLayout);
    WHBLogPrint("WIIU_SCENE_FLOW_SETUP populate tree");
    populate(*source, sourceLayout, "Calibration");
    require(sourceLayout.managers.size() == 1 && sourceLayout.managers.front().path == ".", "root script");
    const auto& fields = sourceLayout.managers.front().bindings;
    const auto animator = std::find_if(fields.begin(), fields.end(), [](const auto& field) {
        return field.field == "animator" && field.kind == "node" && field.stringValues.size() == 1;
    });
    require(animator != fields.end(), "exported AnimationPlayer");
    AnimationPlayerRef player{animator->stringValues.front()};
    require(source->getNode(player.path), "AnimationPlayer node");
    source->animator = &player;
    auto* moving = source->getNode("Moving");
    require(source->get_child_count() == 2 && moving, "scene node hierarchy");

    WHBLogPrint("WIIU_SCENE_FLOW_SETUP bind scene signals");
    SceneSignalBindings signals;
    require(signals.bind(sourceLayout.signalConnections,
        [&](const auto& path, const auto& name) -> GodotSignal* {
            auto* node = source->getNode(path);
            return node ? node->declaredSignal(name) : nullptr;
        },
        [&](const auto& path) { return source->getNode(path); },
        [](const auto& error) { WHBLogPrint(error.c_str()); }), "persistent connections");
    WHBLogPrint("WIIU_SCENE_FLOW_SETUP read animation");
    content::AutoplaySet set;
    std::istringstream clips(kCalibrationAnimations);
    std::string error;
    const bool loaded = content::loadAutoplaySet(clips, set, error);
    if (!loaded) WHBLogPrint(error.c_str());
    require(loaded, "animation layout");
    WHBLogPrint("WIIU_SCENE_FLOW_SETUP bind animation");
    animations.bind(source.get(), set);
    {
        runtime_owner::Guard owner(source->lifetime);
        WHBLogPrint("WIIU_SCENE_FLOW_SETUP run source script");
        co::detach(source->init());
    }
    check(source->stage == 1, "source ready 1");
    check(source->verify_range(), "range iteration");
    animations.process(0.5f);
    check(source->stage == 1 && std::abs(moving->getLocalPosition().x - 2.0f) < 0.0001f, "halfway 1 x2");
    deferred_calls::flush();
    check(source->stage == 10, "deferred chain 10");
    animations.process(0.5f);
    check(source->stage == 20 && std::abs(moving->getLocalPosition().x - 4.0f) < 0.0001f, "finished 20 x4");
    deferred_calls::flush();
    timers.update(0.f);

    require(route == "res://report.tscn", "scene route");
    const int exitStage = source->stage;
    const std::weak_ptr<int> previousLifetime = source->lifetime;
    require(animations.playAnimation(player.path, "calibrate"), "second animation");
    animations.process(0.5f);
    signals.clear();
    animations.clear();
    deferred_calls::flush();
    require(source->stage == exitStage, "stale animation call cleared");
    source.reset();
    co::drainDeferredDestroy();

    CalibrationReport report;
    const auto destinationLayout = readLayout(kReportLayout);
    require(destinationLayout.managers.size() == 1 && destinationLayout.managers.front().path == ".", "destination script");
    populate(report, destinationLayout, "Report");
    {
        runtime_owner::Guard owner(report.lifetime);
        co::detach(report.init());
    }
    check(previousLifetime.expired() && exitStage == 120 && report.stage == 7, "changed scene 120 7");
    frame_events::process.emit();
    check(report.stage == 8, "destination 8");

    g_app = nullptr;
    g_autoplay = nullptr;
    g_timers = nullptr;
}

} // namespace

int main() {
    WHBProcInit();
    WHBLogCafeInit();
    WHBLogPrint("WIIU_SCENE_FLOW_SETUP begin");
    const bool console = WHBLogConsoleInit();
    exercise();
    if (console) {
        while (WHBProcIsRunning()) WHBLogConsoleDraw();
        WHBLogConsoleFree();
    }
    WHBLogCafeDeinit();
    WHBProcShutdown();
}
