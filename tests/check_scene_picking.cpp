#include "scene/scene_picking.h"
#include "content/layout_loader.h"
#include <cassert>
#include <cmath>
#include <fstream>
#include <iostream>
#include <random>
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
static void ensureNodesForPath(Node* root, const std::string& path) {
    Node* cur = root;
    size_t start = 0;
    while (start < path.size()) {
        size_t slash = path.find('/', start);
        std::string seg = (slash == std::string::npos) ? path.substr(start) : path.substr(start, slash - start);
        Node* next = nullptr;
        for (auto& ch : cur->children) {
            if (ch->name == seg) { next = ch.get(); break; }
        }
        if (!next) {
            auto n = std::make_unique<Node>();
            n->name = seg;
            next = n.get();
            cur->addChild(std::move(n));
        }
        cur = next;
        if (slash == std::string::npos) break;
        start = slash + 1;
    }
}
int main() {
    Node root;
    auto parent=std::make_unique<Node>(); parent->name="Highlight"; parent->visible=false;
    auto body=std::make_unique<Node>(); body->name="Body"; Node* bodyRef=body.get();
    auto shape=std::make_unique<Node>(); shape->name="Shape"; Node* shapeRef=shape.get();
    body->addChild(std::move(shape)); parent->addChild(std::move(body)); root.addChild(std::move(parent));
    content::SceneLayout layout; content::LayoutCollider collider;
    collider.bodyPath="Highlight/Body"; collider.shapePath="Highlight/Body/Shape"; collider.size={2,2,2};
    layout.colliders.push_back(collider);
    ScenePicking picking; picking.build(layout,&root);
    const auto hit=[&] { return picking.intersectRay({0,0,4},{0,0,-4}); };
    assert(hit().hit && hit().collider==bodyRef);
    assert(!picking.intersectRay({0,0,4},{0,0,-4},[](Node*,Node*){return false;}).hit);
    assert(picking.intersectRay({0,0,4},{0,0,-4},[&](Node* body,Node* shape){return body==bodyRef && shape==shapeRef;}).hit);
    Vec3 center; assert(picking.colliderCenter(shapeRef,center) && std::fabs(center.x)<1e-5f);
    shapeRef->disabled=true; assert(!hit().hit);
    shapeRef->disabled=false; assert(hit().hit);
    bodyRef->collision_layer=0; assert(!hit().hit);
    bodyRef->collision_layer=1; bodyRef->setLocalPosition({5,0,0}); assert(!hit().hit);
    bodyRef->setLocalPosition({0,0,0}); assert(hit().hit);
    // Animated child shape must move independently of the unchanged body.
    shapeRef->setLocalPosition({5,0,0});assert(!hit().hit);
    assert(picking.colliderCenter(shapeRef,center) && std::abs(center.x-5)<.001f);
    shapeRef->setLocalPosition({0,0,0});assert(hit().hit);
    root.children.clear(); assert(!hit().hit);

    // Verify CylinderShape3D ray picking (side hit, top/bottom cap hit, miss, brute-force parity).
    {
        Node cylRoot;
        auto cBody = std::make_unique<Node>(); cBody->name = "BeerBody"; Node* cBodyRef = cBody.get();
        auto cShape = std::make_unique<Node>(); cShape->name = "BeerShape";
        cBody->addChild(std::move(cShape)); cylRoot.addChild(std::move(cBody));
        content::SceneLayout cLayout;
        content::LayoutCollider cc;
        cc.bodyPath = "BeerBody"; cc.shapePath = "BeerBody/BeerShape";
        cc.kind = content::LayoutCollider::CYLINDER;
        cc.radius = 0.78f; cc.height = 4.9f;
        cLayout.colliders.push_back(cc);
        ScenePicking cPick; cPick.build(cLayout, &cylRoot);
        auto side = cPick.intersectRay({0, 0, 5}, {0, 0, -5});
        auto sideBf = cPick.intersectRayBruteForce({0, 0, 5}, {0, 0, -5});
        assert(side.hit && sideBf.hit && side.collider == cBodyRef && sideBf.collider == cBodyRef);
        assert(std::fabs(side.position.z - 0.78f) < 1e-4f && std::fabs(side.normal.z - 1.0f) < 1e-4f);
        auto topCap = cPick.intersectRay({0.2f, 5.0f, 0.1f}, {0.2f, -5.0f, 0.1f});
        assert(topCap.hit && topCap.collider == cBodyRef);
        assert(std::fabs(topCap.position.y - 2.45f) < 1e-4f && std::fabs(topCap.normal.y - 1.0f) < 1e-4f);
        auto botCap = cPick.intersectRay({0.0f, -5.0f, 0.0f}, {0.0f, 5.0f, 0.0f});
        assert(botCap.hit && botCap.collider == cBodyRef);
        assert(std::fabs(botCap.position.y + 2.45f) < 1e-4f && std::fabs(botCap.normal.y + 1.0f) < 1e-4f);
        assert(!cPick.intersectRay({1.0f, 0, 5}, {1.0f, 0, -5}).hit);
        assert(!cPick.intersectRay({0, 3.0f, 5}, {0, 3.0f, -5}).hit);
        std::cout << "PASS: CylinderShape3D ray picking (side, top/bottom caps, misses, brute-force parity)\n";
    }

    // Verify exported SP and MP beer prefabs have cylinder colliders and are pickable.
    for (const char* beerLayoutPath : {
            "ports/wiiu/content/scenes/prefab_item_beer_can.layout",
            "ports/wiiu/content/scenes/prefab_mp_item_beer.layout"}) {
        content::SceneLayout bLayout;
        std::string bErr;
        std::ifstream bIn(beerLayoutPath);
        assert(bIn && content::loadSceneLayout(bIn, bLayout, bErr));
        assert(!bLayout.colliders.empty() && bLayout.colliders[0].kind == content::LayoutCollider::CYLINDER);
        Node bRoot;
        for (const auto& lc : bLayout.colliders) {
            ensureNodesForPath(&bRoot, lc.bodyPath);
            if (!lc.shapePath.empty()) ensureNodesForPath(&bRoot, lc.shapePath);
        }
        ScenePicking bPick; bPick.build(bLayout, &bRoot);
        Vec3 center{};
        Node* bShape = bRoot.getNode(bLayout.colliders[0].shapePath);
        assert(bPick.colliderCenter(bShape, center));
        auto bHit = bPick.intersectRay({center.x, center.y, center.z + 5.0f}, {center.x, center.y, center.z - 5.0f});
        assert(bHit.hit && bHit.collider != nullptr);
    }
    std::cout << "PASS: SP and MP beer prefabs export CylinderShape3D colliders and are pickable\n";

    // Verify BVH concave trimesh ray picking matches brute-force 100% on real mp_main.layout colliders.
    content::SceneLayout mpLayout;
    std::string mpErr;
    std::ifstream mpIn("ports/wiiu/content/scenes/mp_main.layout");
    if (mpIn && content::loadSceneLayout(mpIn, mpLayout, mpErr) && !mpLayout.colliders.empty()) {
        Node mpRoot;
        for (const auto& lc : mpLayout.colliders) {
            ensureNodesForPath(&mpRoot, lc.bodyPath);
            if (!lc.shapePath.empty()) ensureNodesForPath(&mpRoot, lc.shapePath);
        }
        ScenePicking mpPick;
        mpPick.build(mpLayout, &mpRoot);
        std::mt19937 rng(42);
        std::uniform_real_distribution<float> ox(-6.0f, 6.0f), oy(0.5f, 6.0f), oz(-6.0f, 6.0f);
        std::uniform_real_distribution<float> tx(-4.0f, 4.0f), ty(-2.0f, 2.0f), tz(-4.0f, 4.0f);
        int hits = 0;
        for (int i = 0; i < 1500; ++i) {
            Vec3 from{ox(rng), oy(rng), oz(rng)};
            Vec3 to{tx(rng), ty(rng), tz(rng)};
            auto a = mpPick.intersectRay(from, to);
            auto b = mpPick.intersectRayBruteForce(from, to);
            assert(a.hit == b.hit);
            assert(a.collider == b.collider);
            if (a.hit) {
                ++hits;
                assert(std::fabs(a.position.x - b.position.x) < 1e-4f);
                assert(std::fabs(a.position.y - b.position.y) < 1e-4f);
                assert(std::fabs(a.position.z - b.position.z) < 1e-4f);
                assert(std::fabs(a.normal.x - b.normal.x) < 1e-4f);
                assert(std::fabs(a.normal.y - b.normal.y) < 1e-4f);
                assert(std::fabs(a.normal.z - b.normal.z) < 1e-4f);
            }
        }
        assert(hits > 100);
        std::cout << "PASS: concave BVH vs brute-force 100% parity on mp_main.layout (1500 rays, " << hits << " hits)\n";
    }

    // Verify hover-lift collider decoupling (pickingHoverOffset): a static ray on an
    // item's bottom edge must stay locked onto the item throughout hover-lift (0 jitter),
    // lifted upper regions remain pickable while hovered, and clearing the offset restores
    // single-pose picking (including under a rotated -90 deg MP player socket parent).
    {
        Node hoverRoot;
        auto socket = std::make_unique<Node>(); socket->name = "Socket1";
        socket->rotation_degrees = {0.0f, -90.0f, 0.0f};
        auto item = std::make_unique<Node>(); item->name = "ItemParent"; Node* itemRef = item.get();
        auto sb = std::make_unique<Node>(); sb->name = "StaticBody3D"; Node* sbRef = sb.get();
        auto cs = std::make_unique<Node>(); cs->name = "CollisionShape3D";
        sb->addChild(std::move(cs));
        item->addChild(std::move(sb));
        socket->addChild(std::move(item));
        hoverRoot.addChild(std::move(socket));
        hoverRoot.synchronizeTreeProperties();

        content::SceneLayout hLayout;
        content::LayoutCollider hc;
        hc.bodyPath = "Socket1/ItemParent/StaticBody3D";
        hc.shapePath = "Socket1/ItemParent/StaticBody3D/CollisionShape3D";
        hc.kind = content::LayoutCollider::BOX;
        hc.size = {1.0f, 0.4f, 1.0f}; // rest y in [-0.2, +0.2]
        hLayout.colliders.push_back(hc);
        ScenePicking hPick;
        hPick.build(hLayout, &hoverRoot);

        const float origY = 0.2f;
        const float liftY = 0.65f; // lifts above rest top (rest y in [0.0, 0.4], lifted y in [0.45, 0.85])
        itemRef->setLocalPosition({0.0f, origY, 0.0f});
        const Vec3 rayFrom{0.0f, 0.08f, 4.0f};
        const Vec3 rayTo{0.0f, 0.08f, -4.0f}; // grazes bottom edge of resting item

        // Sanity: at rest ray hits.
        assert(hPick.intersectRay(rayFrom, rayTo).collider == sbRef);
        // Without pickingHoverOffset, lifting pushes collider above ray (the jitter bug).
        itemRef->setLocalPosition({0.0f, liftY, 0.0f});
        assert(!hPick.intersectRay(rayFrom, rayTo).hit);

        // With pickingHoverOffset, ray remains stably locked across 60 simulated hover frames.
        itemRef->setLocalPosition({0.0f, origY, 0.0f});
        itemRef->pickingHoverOffset = {0.0f, 0.0f, 0.0f};
        int transitions = 0;
        bool hovered = false;
        for (int frame = 0; frame < 60; ++frame) {
            const auto res = hPick.intersectRay(rayFrom, rayTo);
            const auto bf = hPick.intersectRayBruteForce(rayFrom, rayTo);
            assert(res.hit == bf.hit && res.collider == bf.collider);
            const bool nowHovered = res.hit && res.collider == sbRef;
            if (nowHovered != hovered) {
                ++transitions;
                hovered = nowHovered;
            }
            const float targetY = hovered ? liftY : origY;
            const float nextY = itemRef->position.y + (targetY - itemRef->position.y) * 0.5f;
            itemRef->setLocalPosition({0.0f, nextY, 0.0f});
            itemRef->pickingHoverOffset = {0.0f, nextY - origY, 0.0f};
        }
        assert(hovered && transitions == 1);

        // Upper lifted portion is also clickable while hovered.
        const auto topHit = hPick.intersectRay({0.0f, 0.70f, 4.0f}, {0.0f, 0.70f, -4.0f});
        assert(topHit.hit && topHit.collider == sbRef);
        // Ray clearly outside both rest and lifted poses misses.
        assert(!hPick.intersectRay({0.0f, 1.2f, 4.0f}, {0.0f, 1.2f, -4.0f}).hit);
        // Clearing pickingHoverOffset restores single-pose picking cleanly.
        itemRef->pickingHoverOffset = {0.0f, 0.0f, 0.0f};
        assert(!hPick.intersectRay(rayFrom, rayTo).hit);
        std::cout << "PASS: hover-lift pickingHoverOffset eliminates edge oscillation under rotated parent\n";
    }
    std::cout << "PASS: hidden highlight collider, shape disable/re-enable, layer, movement and lifetime\n";
}
