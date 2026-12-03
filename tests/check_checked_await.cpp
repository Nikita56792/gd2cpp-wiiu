#include "core/co_task.h"

#include <cassert>
#include <cstdio>
#include <memory>

#ifdef __WIIU__
#include <whb/log.h>
#include <whb/log_cafe.h>
#include <whb/log_console.h>
#include <whb/proc.h>
#endif

TimerQueue* g_timers = nullptr;

namespace {

struct Trace {
    int before = 0;
    int after = 0;
    int destructed = 0;
};

struct Scope {
    Trace& trace;
    ~Scope() { ++trace.destructed; }
};

co::CheckedTask awaitEvent(GodotSignal& event, Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    if (!(co_await co::waitSignal(event))) co_return;
    ++trace.after;
}

co::CheckedTask awaitNested(GodotSignal& event, Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    if (!(co_await awaitEvent(event, trace))) co_return;
    ++trace.after;
}

co::CheckedTask awaitTimer(Trace& trace, float delay = 0.f, bool ignoreTimeScale = false) {
    Scope scope{trace};
    ++trace.before;
    if (!(co_await co::waitChecked(delay, true, ignoreTimeScale))) co_return;
    ++trace.after;
}

co::CheckedValueTask<std::string> awaitText(GodotSignal& event, Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    auto captured = co_await co::waitSignalValue(event);
    if (!captured) co_return co::cancelled;
    ++trace.after;
    co_return captured->asString();
}

co::CheckedTask awaitTextAndRecord(GodotSignal& event, Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    auto captured = co_await awaitText(event, trace);
    if (!captured) co_return;
    assert(*captured == "sampled value with an allocated string");
    ++trace.after;
}

void log(const char* result) {
#ifdef __WIIU__
    WHBLogPrint(result);
#else
    std::puts(result);
#endif
}

co::Task awaitLegacySignal(GodotSignal& signal, Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    if (!(co_await co::waitSignal(signal))) co_return;
    ++trace.after;
}

co::Task awaitThreeLegacyTimers(Trace& trace) {
    Scope scope{trace};
    ++trace.before;
    co_await co::wait(.1f);
    ++trace.after;
    co_await co::wait(2.5f);
    ++trace.after;
    co_await co::wait(.3f);
    ++trace.after;
}

void exercise() {
    TimerQueue timers;
    g_timers = &timers;
    Trace resumed;
    for (int scene=0;scene<128;++scene) {
        timers.clear();
        const auto lifetime=std::make_shared<int>(scene);
        {
            runtime_owner::Guard owner(lifetime);
            co::detach(awaitThreeLegacyTimers(resumed));
        }
        for(float interval:{.11f,2.51f,.31f}) {
            const std::vector<std::string> churn(37,std::string(93,'x'));
            timers.update(interval);
        }
        assert(resumed.after == (scene+1)*3 && resumed.destructed == scene+1);
    }
    log("WIIU_CHECKED_AWAIT repeated legacy three-timer scene entry PASS");

    Trace legacy;
    GodotSignal liveEmitter;
    {
        const auto lifetime = std::make_shared<int>(0);
        runtime_owner::Guard owner(lifetime);
        co::detach(awaitLegacySignal(liveEmitter, legacy));
        assert(legacy.before == 1 && legacy.after == 0);
    }
    co::drainDeferredDestroy();
    liveEmitter.emit();
    assert(legacy.after == 0 && legacy.destructed == 1);
    log("WIIU_CHECKED_AWAIT legacy owner teardown PASS");

    Trace emitted;
    {
        GodotSignal signal;
        co::detach(awaitNested(signal, emitted));
        assert(emitted.before == 2 && emitted.after == 0);
        signal.emit("test payload");
        signal.emit();
        assert(emitted.after == 2 && emitted.destructed == 2);
    }
    log("WIIU_CHECKED_AWAIT signal PASS");

    Trace emitterRemoved;
    {
        GodotSignal signal;
        co::detach(awaitNested(signal, emitterRemoved));
    }
    co::drainDeferredDestroy();
    assert(emitterRemoved.before == 2 && emitterRemoved.after == 0 && emitterRemoved.destructed == 2);
    log("WIIU_CHECKED_AWAIT emitter teardown PASS");

    Trace receiverRemoved;
    GodotSignal survivingEmitter;
    {
        auto lifetime = std::make_shared<int>(0);
        runtime_owner::Guard owner(lifetime);
        co::detach(awaitNested(survivingEmitter, receiverRemoved));
    }
    co::drainDeferredDestroy();
    survivingEmitter.emit();
    assert(receiverRemoved.before == 2 && receiverRemoved.after == 0 && receiverRemoved.destructed == 2);
    log("WIIU_CHECKED_AWAIT receiver teardown PASS");

    Trace cancelledTimer;
    co::detach(awaitTimer(cancelledTimer));
    timers.clear();
    co::drainDeferredDestroy();
    assert(cancelledTimer.before == 1 && cancelledTimer.after == 0 && cancelledTimer.destructed == 1);

    Trace completedTimer;
    co::detach(awaitTimer(completedTimer));
    assert(completedTimer.before == 1 && completedTimer.after == 0);
    timers.update(0);
    assert(completedTimer.after == 1 && completedTimer.destructed == 1);
    Trace scaled;
    Trace real;
    co::detach(awaitTimer(scaled, 0.5f, false));
    co::detach(awaitTimer(real, 0.5f, true));
    timers.update(0.25f, 0.5f, false);
    assert(scaled.after == 0 && real.after == 1);
    timers.update(0.25f, 0.5f, false);
    assert(scaled.after == 1 && real.after == 1);
    bool paused = false;
    bool pauseSensitiveFired = false;
    timers.createSceneTimer(0.f, true, false, [&] { paused = true; });
    timers.createSceneTimer(0.f, false, false, [&] { pauseSensitiveFired = true; });
    timers.update(0.f, 0.f, [&] { return paused; });
    assert(paused && !pauseSensitiveFired);
    paused = false;
    timers.update(0.f, 0.f, [&] { return paused; });
    assert(pauseSensitiveFired);
    log("WIIU_CHECKED_AWAIT timer PASS");

    Trace valueDelivered;
    {
        GodotSignal event;
        co::detach(awaitTextAndRecord(event, valueDelivered));
        assert(valueDelivered.before == 2 && valueDelivered.after == 0);
        event.emit("sampled value with an allocated string");
    }
    assert(valueDelivered.after == 2 && valueDelivered.destructed == 2);

    Trace cancelledValue;
    {
        GodotSignal event;
        co::detach(awaitTextAndRecord(event, cancelledValue));
    }
    co::drainDeferredDestroy();
    assert(cancelledValue.before == 2 && cancelledValue.after == 0 && cancelledValue.destructed == 2);
    log("WIIU_CHECKED_AWAIT value return and cancellation PASS");
    g_timers = nullptr;
}
} // namespace

int main() {
#ifdef __WIIU__
    WHBProcInit();
    WHBLogCafeInit();
    const bool console = WHBLogConsoleInit();
#endif
    log("WIIU_CHECKED_AWAIT begin");
    exercise();
    log("WIIU_CHECKED_AWAIT ALL PASS");
#ifdef __WIIU__
    if (console) {
        while (WHBProcIsRunning()) WHBLogConsoleDraw();
        WHBLogConsoleFree();
    }
    WHBLogCafeDeinit();
    WHBProcShutdown();
#endif
}
