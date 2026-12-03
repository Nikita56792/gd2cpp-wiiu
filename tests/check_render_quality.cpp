#include "core/render_quality.h"
#include <cassert>
#include <cstdio>
int main() {
    RenderQuality q; q.configure("auto");
    for (int i=0;i<180;++i) assert(!q.observe(16.667,true));
    assert(q.width()==1920);
    for (int i=0;i<180;++i) assert(!q.observe(33.333,true));
    assert(q.width()==1920);
    for (int i=0;i<20;++i) assert(!q.observe(500,true,true));
    for (int i=0;i<180;++i) assert(!q.observe(50,false));
    for (int i=0;i<29;++i) assert(!q.observe(40,true));
    assert(q.observe(40,true)); assert(q.width()==1280 && q.height()==720);
    for (int i=0;i<300;++i) assert(!q.observe(50,true));
    assert(q.width()==1280);
    q.configure("auto");
    for (int i=0;i<29;++i) assert(!q.observe(150,true));
    assert(q.observe(150,true) && q.width()==1280);
    q.configure("1080"); for (int i=0;i<180;++i) assert(!q.observe(50,true));
    assert(q.width()==1920);
    q.configure("720"); assert(q.width()==1280 && q.height()==720);
    puts("PASS: native1080, sustained-load720 floor, IO spike exclusion, no flapping, forced profiles");
}
