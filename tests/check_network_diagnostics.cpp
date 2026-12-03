#include "core/network_diagnostics.h"
#include <cassert>
#include <cstdio>
#include <cstring>
#include <string>

int main() {
    using namespace network_diagnostics;

    // 1. Ring buffer push/pop, wraparound, and overflow drop accounting.
    PacketQueue<4> q;
    assert(q.pushMessage("alpha") == 1);
    assert(q.pushMessage("beta") == 1);
    assert(q.pushMessage("gamma") == 1);
    assert(q.pushMessage("delta") == 1);
    assert(q.count == 4 && q.dropped == 0);
    // Queue is full; pushing drops cleanly without corrupting buffered entries.
    assert(q.pushMessage("epsilon") == 0);
    assert(q.dropped == 1 && q.count == 4);

    Packet p{};
    assert(q.pop(p) && std::strcmp(p.text, "alpha") == 0);
    assert(q.pop(p) && std::strcmp(p.text, "beta") == 0);
    // Wraparound push
    assert(q.pushMessage("zeta") == 1);
    assert(q.pushMessage("eta") == 1);
    assert(q.pop(p) && std::strcmp(p.text, "gamma") == 0);
    assert(q.pop(p) && std::strcmp(p.text, "delta") == 0);
    assert(q.pop(p) && std::strcmp(p.text, "zeta") == 0);
    assert(q.pop(p) && std::strcmp(p.text, "eta") == 0);
    assert(!q.pop(p));

    // 2. Oversized message chunking across multiple packets.
    q.reset();
    std::string big(2100, 'X');
    const uint32_t chunks = q.pushMessage(big.c_str());
    assert(chunks == 3 && q.count == 3 && q.dropped == 0);
    std::string reconstructed;
    while (q.pop(p)) reconstructed.append(p.text, p.size);
    assert(reconstructed == big);

    // 3. Elapsed time clamping against cross-core clock skew / wraparound.
    assert(clampElapsedMs(1000, 900) == 100);
    assert(clampElapsedMs(900, 1000) == 0);
    assert(clampElapsedMs(5, 0xFFFFFFFCu) == 9); // 32-bit wrap forward

    // 4. OBR1 packet formatting.
    char wire[1200]{};
    const char* payload = "frame=42 stage=tv_3d";
    const int n = formatPacket(wire, sizeof(wire), 0x1234ABCDu, 7, 9999, "heartbeat", payload, std::strlen(payload));
    assert(n > 0);
    assert(std::string(wire, static_cast<std::size_t>(n)) == "OBR1 1234abcd 7 9999 heartbeat frame=42 stage=tv_3d");
    // Oversized packet rejected cleanly.
    assert(formatPacket(wire, 16, 1, 1, 1, "log", payload, std::strlen(payload)) < 0);

    // 5. Control command parser.
    ControlCommandState ctl;
    assert(std::strcmp(applyControlCommand("PING", ctl), "ok=pong") == 0);
    assert(std::strcmp(applyControlCommand("PROFILE 1", ctl), "ok=profile_on") == 0 && ctl.gpuProfileOverride.load() == 1);
    assert(std::strcmp(applyControlCommand("PROFILE 0", ctl), "ok=profile_off") == 0 && ctl.gpuProfileOverride.load() == 0);
    assert(std::strcmp(applyControlCommand("PROFILE ONCE", ctl), "ok=profile_once") == 0 && ctl.profileOnceRequested.load());
    assert(std::strcmp(applyControlCommand("TRACE 1", ctl), "ok=trace_on") == 0 && ctl.gpuTraceOverride.load() == 1);
    assert(std::strcmp(applyControlCommand("PMC 2", ctl), "ok=pmc_l2") == 0 && ctl.pmcMode.load() == 2);
    assert(std::strcmp(applyControlCommand("MEM", ctl), "ok=mem_queued") == 0 && ctl.memDumpRequested.load());
    assert(std::strcmp(applyControlCommand("STACK", ctl), "ok=stack_queued") == 0 && ctl.stackSampleRequested.load());
    assert(std::strcmp(applyControlCommand("WATCHDOG 20000", ctl), "ok=watchdog_set") == 0 && ctl.watchdogMs.load() == 20000);
    assert(std::strcmp(applyControlCommand("WATCHDOG 0", ctl), "ok=watchdog_off") == 0 && ctl.watchdogMs.load() == 0);
    assert(std::strcmp(applyControlCommand("WATCHDOG 500", ctl), "err=bad_watchdog_ms") == 0);
    assert(std::strcmp(applyControlCommand("EXIT", ctl), "ok=exit_queued") == 0 && ctl.exitRequested.load());
    assert(std::strcmp(applyControlCommand("KILL", ctl), "ok=kill_to_menu") == 0 && ctl.killToMenuRequested.load());
    assert(std::strcmp(applyControlCommand("REBOOT", ctl), "ok=rebooting") == 0 && ctl.rebootRequested.load());
    assert(std::strcmp(applyControlCommand("NOPE", ctl), "err=unknown_cmd") == 0);

    std::puts("PASS: network diagnostics ring buffer, wraparound, OBR1 framing and control commands");
    return 0;
}
