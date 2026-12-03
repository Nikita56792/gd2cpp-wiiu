#include "scene/static_batch_members.h"
#include <cassert>
#include <cstdio>
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
int main() {
    Node room;
    auto first=std::make_unique<Node>(); auto second=std::make_unique<Node>();
    Node* a=first.get(); Node* b=second.get();
    room.addChild(std::move(first)); room.addChild(std::move(second));
    room.captureStaticBaseline();
    StaticBatchMembers batch; batch.add(*a); batch.add(*b); batch.activate();
    assert(batch.unchanged() && a->inStaticRenderBatch && b->inStaticRenderBatch);
    Node unrelated; unrelated.setVisible(false); assert(batch.unchanged());
    a->setModulateAlpha(.5f); assert(!batch.unchanged());
    batch.detach(); assert(!a->inStaticRenderBatch && !b->inStaticRenderBatch);
    // A different, unchanged group remains usable. A deleted member may never
    // be dereferenced, including when its old address is subsequently reused.
    StaticBatchMembers live; live.add(*b); live.activate(); assert(live.unchanged());
    auto dying=std::make_unique<Node>(); dying->captureStaticBaseline();
    StaticBatchMembers expired; expired.add(*dying); expired.activate();
    dying.reset(); assert(!expired.unchanged()); expired.detach();
    assert(live.unchanged());
    room.setLocalPosition({1,0,0}); assert(!live.unchanged()); live.detach();
    // Detaching an unrelated static helper must not invalidate geometry.
    Node owner; auto helper=std::make_unique<Node>(); Node* raw=helper.get();
    owner.addChild(std::move(helper)); owner.captureStaticBaseline();
    const auto generation=Node::getStaticBatchMutationGeneration();
    owner.removeChild(raw); delete raw;
    assert(Node::getStaticBatchMutationGeneration()==generation);
    puts("PASS: changed-group demotion, unaffected group retention, parent mutation, deleted member lifetime and unbatched removal");
}
