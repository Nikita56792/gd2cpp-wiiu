#include "gfx/gx2_completion.h"
#include <cassert>
#include <cstdio>

static OSTime submitted=0,retired=0,nextSubmitted=0,nextRetired=0;
static BOOL result=0;
static int stage=0;
BOOL GX2DrawDone() {assert(stage==0);stage=1;submitted=nextSubmitted;retired=nextRetired;return result;}
OSTime GX2GetLastSubmittedTimeStamp() {assert(stage==1);stage=2;return submitted;}
OSTime GX2GetRetiredTimeStamp() {assert(stage==2);stage=3;return retired;}
static bool complete(BOOL apiResult,OSTime sent,OSTime done) {
    result=apiResult;nextSubmitted=sent;nextRetired=done;stage=0;
    const bool completed=gx2DrainCompleted();assert(stage==3);return completed;
}
int main() {
    assert(complete(0,42,42)); // Cemu 2.6's undefined/zero BOOL return
    assert(!complete(0,43,42)); // failed native drain never licenses reuse
    assert(!complete(1,44,43)); // a success register alone is insufficient
    assert(complete(1,44,45));
    assert(!complete(0,(1ULL<<40)+2,(1ULL<<40)+1));
    assert(complete(0,(1ULL<<40)+2,(1ULL<<40)+2));
    std::puts("PASS: GPU retirement uses 64-bit post-drain timestamps, including Cemu 2.6 void return and native timeout");
}
