#include "scene/node.h"
#include "core/co_task.h"
#include <cassert>
#include <iostream>

// Camera platform boundary is unused by these signal tests.
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }

TimerQueue* g_timers = nullptr;

co::Task waitNextUpdate(bool& resumed) {
    co_await co::wait(0);
    resumed = true;
}

struct ButtonFixture : Node {
    GodotSignal is_pressed;
    ButtonFixture() { registerSignal("is_pressed", &is_pressed); }
};
int main() {
    ButtonFixture button;
    int retry = 0, pressed = 0;
    button.is_pressed.connect([&] { ++retry; });
    button.connect("is_pressed", [&] { ++pressed; });
    button.emit_signal("is_pressed");
    assert(retry == 1 && pressed == 1);
    button.is_pressed.emit();
    assert(retry == 2 && pressed == 2);
    Node control;
    int focused = 0;
    control.connect("focus_entered", [&] { ++focused; });
    control.emit_signal("focus_entered");
    assert(focused == 1);
    control.disconnect("focus_entered");
    control.emit_signal("focus_entered");
    assert(focused == 1);
    GodotSignal reentrant;
    int calls = 0;
    reentrant.connect([&] { ++calls; reentrant.connect([&] { ++calls; }); });
    reentrant.emit();
    assert(calls == 1);
    reentrant.emit();
    assert(calls == 3);
    GodotSignal named;
    int delivered = 0;
    named.connectOnce([&](std::span<const Variant> values) {
        assert(values.size() == 1 && values.front().asString() == "complete");
        ++delivered;
        named.emit("nested");
    });
    named.emit("complete");
    assert(delivered == 1);

    auto ephemeral = std::make_unique<Node>();
    ephemeral->signal("removed").connect([&] { ephemeral.reset(); });
    ephemeral->emit_signal("removed");
    assert(!ephemeral);

    TimerQueue timers;
    g_timers = &timers;
    bool resumed = false;
    co::detach(waitNextUpdate(resumed));
    assert(!resumed);
    timers.update(0);
    assert(resumed);

    TimerHandle later = 0;
    int fired = 0;
    timers.createOneShot(0, [&] {
        timers.cancel(later);
        timers.createOneShot(0, [&] { ++fired; });
        timers.update(0); // nested updates do not fire newly scheduled work
    });
    later = timers.createRepeating(0, [&] { assert(false); });
    timers.update(0);
    assert(fired == 0);
    timers.update(0);
    assert(fired == 1);
    timers.createOneShot(0, [&] { timers.clear(); });
    timers.createOneShot(0, [&] { assert(false); });
    timers.update(0);
    g_timers = nullptr;
    std::cout << "PASS: direct/named button signals, built-in focus, disconnect, reentrant connect, payloads, one-shot signals and timer cancellation\n";
}
