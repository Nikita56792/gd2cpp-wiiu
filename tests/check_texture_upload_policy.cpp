#include "gfx/texture_upload_policy.h"
#include <cassert>
#include <cstdio>

int main() {
    // The hardware fault was BC1 with a single linear mip. Deferred BC1/2/3
    // must follow the same tiled path as preload; RGBA may remain linear.
    assert(nativeTextureNeedsTiling(true, false));
    assert(nativeTextureNeedsTiling(true, true));
    assert(nativeTextureNeedsTiling(false, true));
    assert(!nativeTextureNeedsTiling(false, false));

    TextureDrawRequests requests;
    assert(!requests.defer("preload"));
    requests.setDrawing(true);
    assert(requests.defer("cigarette.gxt"));
    assert(requests.defer("cigarette.gxt")); // multiple views / mesh surfaces
    assert(requests.defer("foot.gxt"));
    assert(requests.contains("cigarette.gxt"));
    assert(requests.take().empty()); // upload cannot drain within a pass
    assert(requests.contains("foot.gxt"));
    requests.setDrawing(false);
    auto nextFrame = requests.take();
    assert(nextFrame.size() == 2);
    assert(nextFrame.count("cigarette.gxt") && nextFrame.count("foot.gxt"));
    assert(!requests.contains("cigarette.gxt"));
    assert(requests.take().empty());
    requests.setDrawing(true);
    requests.defer("old-scene.gxt");
    requests.clear();
    requests.setDrawing(false);
    assert(requests.take().empty()); // scene teardown discards stale requests
    std::puts("PASS: BC upload tiling and deferred draw-request lifecycle");
}
