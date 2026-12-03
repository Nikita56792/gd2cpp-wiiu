// Regression tests for Build 114 review items:
//   R1: StreamSlotSync race-free stop/restart ownership & generation isolation
//   R2: WiiUAccountManager + GlobalSteam local MP ID uniqueness (including 0x80000002 Guest collision)
//   R3: AutoplayRuntime animation target cache recovery on late add & node replacement
//   R6: Node::synchronizeProperties() strict-aliasing-free change detection under -O3 -Wstrict-aliasing=2
#include "audio/stream_slot_sync.h"
#include "core/wiiu_accounts.h"
#include "scene/autoplay_runtime.h"
#include "scene/node.h"

#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <memory>
#include <thread>
#include <vector>

Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }
AutoplayRuntime* g_autoplay = nullptr;

namespace {

void require(bool cond, const char* msg) {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", msg);
        std::exit(1);
    }
}

void testR1AudioStreamSlotSync() {
    using openbr_audio::StreamSlotSync;
    // 1. Deterministic test: stop BEFORE claim -> worker cannot claim old generation;
    //    restart publishes new generation with half 1 -> worker claims ONLY gen 2, half 1.
    {
        StreamSlotSync sync;
        const uint32_t g1 = sync.publishStart(0);
        require(g1 == 1u && sync.isActive(), "R1: initial publishStart active");
        // Main thread stops while request is queued (not yet claimed by worker).
        sync.stopAndWait([] {});
        require(!sync.isActive() && sync.phase() == StreamSlotSync::kStopped, "R1: stopped cleanly");
        StreamSlotSync::ClaimedWork w;
        require(!sync.tryClaimWork(w), "R1: worker must not claim stopped slot");

        // Restart slot with generation 2 and request half 1.
        const uint32_t g2 = sync.publishStart(1);
        require(g2 == 2u, "R1: generation incremented");
        require(sync.tryClaimWork(w) && w.generation == g2 && w.half == 1,
                "R1: worker must claim new gen 2 half 1");
        sync.finishWork(w.generation);
        require(sync.isIdle(), "R1: idle after finishWork");
    }

    // 2. Deterministic test: worker claims gen 1 half 0 BEFORE main thread stops ->
    //    main thread MUST block in stopAndWait until worker finishes gen 1, then
    //    restarts gen 2 half 1 without gen 1 corrupting gen 2's buffer or request.
    {
        StreamSlotSync sync;
        const uint32_t g1 = sync.publishStart(0);
        StreamSlotSync::ClaimedWork w1;
        require(sync.tryClaimWork(w1) && w1.generation == g1 && w1.half == 0,
                "R1: worker claimed gen 1 half 0");

        std::atomic<bool> stopFinished{false};
        std::atomic<bool> workerDone{false};
        std::thread stopper([&] {
            sync.stopAndWait([] { std::this_thread::yield(); });
            require(workerDone.load(std::memory_order_acquire),
                    "R1: stopAndWait returned before worker finished!");
            stopFinished.store(true, std::memory_order_release);
        });

        // Give stopper time to enter stopPending wait.
        for (int i = 0; i < 1000; ++i) std::this_thread::yield();
        require(!stopFinished.load(std::memory_order_acquire),
                "R1: stopAndWait must wait while worker holds slot");

        workerDone.store(true, std::memory_order_release);
        sync.finishWork(w1.generation);
        stopper.join();
        require(stopFinished.load(std::memory_order_acquire), "R1: stopper completed after finishWork");
        require(sync.phase() == StreamSlotSync::kStopped, "R1: stopped after worker finished");

        // Stale finishWork for g1 after restart must be a no-op!
        const uint32_t g2 = sync.publishStart(1);
        sync.finishWork(g1);
        require(sync.phase() == StreamSlotSync::kRequested && sync.generation() == g2,
                "R1: stale finishWork must not clear new generation request");
        StreamSlotSync::ClaimedWork w2;
        require(sync.tryClaimWork(w2) && w2.generation == g2 && w2.half == 1,
                "R1: gen 2 request preserved");
        sync.finishWork(w2.generation);
    }

    // 3. Multithreaded stress test: 5000 rapid stop/restart/refill cycles under ASan/UBSan.
    {
        StreamSlotSync sync;
        std::atomic<bool> done{false};
        std::atomic<uint32_t> activeGen{0};
        std::atomic<uint32_t> badGenReads{0};
        std::atomic<uint32_t> filledCount{0};
        int ringHalfGen[2] = {0, 0};

        std::thread worker([&] {
            while (!done.load(std::memory_order_acquire)) {
                StreamSlotSync::ClaimedWork w;
                if (sync.tryClaimWork(w)) {
                    const uint32_t cur = activeGen.load(std::memory_order_acquire);
                    if (cur != w.generation) {
                        badGenReads.fetch_add(1u, std::memory_order_relaxed);
                    }
                    ringHalfGen[w.half] = static_cast<int>(w.generation);
                    filledCount.fetch_add(1u, std::memory_order_relaxed);
                    sync.finishWork(w.generation);
                } else {
                    std::this_thread::yield();
                }
            }
        });

        for (int iter = 0; iter < 5000; ++iter) {
            sync.stopAndWait([] { std::this_thread::yield(); });
            // Exclusive access here: safe to mutate ringHalfGen and activeGen!
            const uint32_t nextExpected = (sync.generation() + 1u) & StreamSlotSync::kGenMask;
            const uint32_t expectedGen = (nextExpected == 0u) ? 1u : nextExpected;
            activeGen.store(expectedGen, std::memory_order_release);
            ringHalfGen[0] = static_cast<int>(expectedGen);
            ringHalfGen[1] = 0;
            const uint32_t g = sync.publishStart(1);
            require(g == expectedGen, "R1 stress: generation mismatch");
            if ((iter & 3) == 0) {
                sync.requestHalf(0);
            }
        }
        sync.stopAndWait([] { std::this_thread::yield(); });
        done.store(true, std::memory_order_release);
        worker.join();
        require(badGenReads.load() == 0u, "R1 stress: worker observed stale or mutated generation!");
    }
    std::printf("PASS: R1 StreamSlotSync race-free stop/restart & stress\n");
}

void testR2AccountIds() {
    auto checkDistinct = [](const WiiUAccountManager& mgr, const char* label) {
        const int id0 = mgr.mpPlayerUserId(0);
        const int id1 = mgr.mpPlayerUserId(1);
        if (id0 <= 0 || id1 <= 0 || id0 == id1) {
            std::fprintf(stderr, "FAIL R2 [%s]: id0=%d id1=%d\n", label, id0, id1);
            std::exit(1);
        }
    };

    // Case 1: Single real account whose persistentId is 0x80000002 (collided with old hardcoded Guest!).
    {
        WiiUAccountManager mgr;
        WiiUAccount realAcc;
        realAcc.slotNo = 2;
        realAcc.persistentId = 0x80000002u;
        realAcc.name = "Nikita";
        realAcc.isDefault = true;
        mgr.initWithAccounts({realAcc});
        require(mgr.count() == 2, "R2: synthetic guest added");
        require(mgr.accountAt(0).persistentId != mgr.accountAt(1).persistentId,
                "R2: guest persistentId must not collide with real account 0x80000002");
        checkDistinct(mgr, "single_0x80000002_vs_guest");

        // Same account picked on both TV and GamePad.
        mgr.setMpPlayerIndex(0, 0);
        mgr.setMpPlayerIndex(1, 0);
        checkDistinct(mgr, "same_account_both_screens");
    }

    // Case 2: Two distinct accounts whose lower 30 bits collide (0x80000005 vs 0xC0000005).
    {
        WiiUAccountManager mgr;
        WiiUAccount a1{1, 0x80000005u, "Alice", "", true, false};
        WiiUAccount a2{2, 0xC0000005u, "Bob", "", false, false};
        mgr.initWithAccounts({a1, a2});
        mgr.setMpPlayerIndex(0, 0);
        mgr.setMpPlayerIndex(1, 1);
        checkDistinct(mgr, "masked_30bit_collision");
    }

    // Case 3: Default fallback (0 accounts).
    {
        WiiUAccountManager mgr;
        mgr.initWithAccounts({});
        checkDistinct(mgr, "empty_fallback");
    }
    std::printf("PASS: R2 WiiUAccountManager distinct local MP IDs\n");
}

void testR3AnimationTargetCacheRecovery() {
    auto makeMoveClip = [](const std::string& targetPath) {
        auto set = std::make_shared<content::AutoplaySet>();
        content::AutoplayAnimation anim;
        anim.playerPath = "Player";
        anim.animationName = "slide";
        anim.length = 2.0f;
        anim.loop = true;
        content::AutoplayTrack track;
        track.type = "value";
        track.targetPath = targetPath;
        track.property = "position";
        track.propKind = content::TrackProp::Position;
        track.valueWidth = 3;
        track.interpMode = 1;
        track.times = {0.0f, 1.0f};
        track.values = {0.0f, 0.0f, 0.0f, 3.0f, 0.0f, 0.0f};
        track.transitions = {1.0f, 1.0f};
        anim.tracks.push_back(track);
        set->animations.push_back(anim);
        return set;
    };

    // Case A: Late-created target added after frame 1.
    {
        auto root = std::make_unique<Node>();
        root->name = "root";
        AutoplayRuntime rt;
        rt.bind(root.get(), makeMoveClip("LateTarget"));
        require(rt.playAnimation("Player", "slide"), "R3a: playAnimation");
        rt.process(0.5f); // target does not exist yet!

        auto late = std::make_unique<Node>();
        late->name = "LateTarget";
        Node* latePtr = late.get();
        root->addChild(std::move(late));

        rt.process(0.5f); // t = 1.0 -> position.x must reach 3.0!
        require(std::fabs(latePtr->position.x - 3.0f) < 1e-4f,
                "R3a: late-created animation target was not resolved after topology change");
    }

    // Case B: Existing target destroyed and replaced with a new node at the same path.
    {
        auto root = std::make_unique<Node>();
        root->name = "root";
        auto first = std::make_unique<Node>();
        first->name = "SwapTarget";
        Node* firstPtr = first.get();
        root->addChild(std::move(first));

        AutoplayRuntime rt;
        rt.bind(root.get(), makeMoveClip("SwapTarget"));
        require(rt.playAnimation("Player", "slide"), "R3b: playAnimation");
        rt.process(0.5f);
        require(std::fabs(firstPtr->position.x - 1.5f) < 1e-4f, "R3b: initial target animated");

        // Destroy original node and attach replacement at same path.
        root->children.clear();
        auto second = std::make_unique<Node>();
        second->name = "SwapTarget";
        Node* secondPtr = second.get();
        root->addChild(std::move(second));

        rt.process(0.5f); // t = 1.0 -> replacement node must reach x = 3.0!
        require(std::fabs(secondPtr->position.x - 3.0f) < 1e-4f,
                "R3b: replacement animation target was not re-resolved after deletion");
    }
    std::printf("PASS: R3 AutoplayRuntime late & replacement target recovery\n");
}

void testR6StrictAliasingSyncProperties() {
    auto node = std::make_unique<Node>();
    node->name = "TestNode";
    node->synchronizeProperties();
    const uint32_t v0 = node->getRenderVersion();
    node->synchronizeProperties();
    require(node->getRenderVersion() == v0, "R6: unchanged node stays clean");

    node->position.x = 2.5f;
    node->synchronizeProperties();
    const uint32_t v1 = node->getRenderVersion();
    require(v1 != v0, "R6: position change detected");

    node->rotation.y = 0.5f;
    node->synchronizeProperties();
    const uint32_t v2 = node->getRenderVersion();
    require(v2 != v1, "R6: rotation change detected");

    node->scale.z = 1.25f;
    node->synchronizeProperties();
    const uint32_t v3 = node->getRenderVersion();
    require(v3 != v2, "R6: scale change detected");

    node->rotation_degrees.x = 45.0f;
    node->synchronizeProperties();
    const uint32_t v4 = node->getRenderVersion();
    require(v4 != v3, "R6: euler change detected");

    node->modulateColor.w = 0.5f;
    node->synchronizeProperties();
    const uint32_t v5 = node->getRenderVersion();
    require(v5 != v4, "R6: modulate change detected");

    node->transparency = 0.3f;
    node->synchronizeProperties();
    const uint32_t v6 = node->getRenderVersion();
    require(v6 != v5, "R6: transparency change detected");

    node->visible = false;
    node->synchronizeProperties();
    const uint32_t v7 = node->getRenderVersion();
    require(v7 != v6, "R6: visible change detected");
    std::printf("PASS: R6 Node::synchronizeProperties strict-aliasing-clean under -O3\n");
}

void testMPHandFingerAnimations() {
    // Reproduce MP player prefab attached inside mp_main:
    //  - Outer scene has global g_autoplay (with 0 hand animations).
    //  - Player prefab root has its own AutoplayRuntime bound (boundAutoplay) with
    //    "__prefab/.../animator_R" finger bone clips.
    //  - Layout builds genericNodes ("hand instance branch", "main hand instance_L",
    //    "main hand instance_R", "animator_L", "animator_R") before meshes, AND
    //    MP_MainHandInstance is a detached script wrapper whose scriptHost is the
    //    in-tree Node3D.
    auto outerScene = std::make_unique<Node>();
    outerScene->name = "Root";
    AutoplayRuntime outerRuntime;
    auto emptySet = std::make_shared<content::AutoplaySet>();
    outerRuntime.bind(outerScene.get(), emptySet);
    g_autoplay = &outerRuntime;

    auto playerPrefab = std::make_unique<Node>();
    playerPrefab->name = "user_instance_0";
    Node* prefabPtr = playerPrefab.get();

    auto handAnchor = std::make_unique<Node>();
    handAnchor->name = "main hand instance";
    Node* handAnchorPtr = handAnchor.get();

    // Shuffled layout child order: branch (0), L (1), R (2); under R: animator_R (0), mesh (1).
    auto branch = std::make_unique<Node>();
    branch->name = "hand instance branch";
    handAnchor->addChild(std::move(branch));

    auto handL = std::make_unique<Node>();
    handL->name = "main hand instance_L";
    Node* handLPtr = handL.get();
    auto animL = std::make_unique<Node>();
    animL->name = "animator_L";
    handL->addChild(std::move(animL));
    handAnchor->addChild(std::move(handL));

    auto handR = std::make_unique<Node>();
    handR->name = "main hand instance_R";
    Node* handRPtr = handR.get();
    auto animR = std::make_unique<Node>();
    animR->name = "animator_R";
    Node* animRPtr = animR.get();
    handR->addChild(std::move(animR));

    auto meshRootR = std::make_unique<Node>();
    meshRootR->name = "hand main instance_R";
    auto skel = std::make_unique<Node>();
    skel->name = "Skeleton3D";
    auto bones = std::make_unique<Node>();
    bones->name = "__bones";
    auto bone0 = std::make_unique<Node>();
    bone0->name = "Bone";
    bone0->isBoneNode = true;
    auto boneFinger = std::make_unique<Node>();
    boneFinger->name = "Bone.008";
    boneFinger->isBoneNode = true;
    Node* fingerPtr = boneFinger.get();
    bone0->addChild(std::move(boneFinger));
    bones->addChild(std::move(bone0));
    skel->addChild(std::move(bones));
    meshRootR->addChild(std::move(skel));
    handR->addChild(std::move(meshRootR));
    handAnchor->addChild(std::move(handR));

    playerPrefab->addChild(std::move(handAnchor));
    outerScene->addChild(std::move(playerPrefab));

    // Bind prefab AutoplayRuntime with reset + finger pose clips under "__prefab/...".
    auto prefabSet = std::make_shared<content::AutoplaySet>();
    const std::string playerPath = "__prefab/main hand instance/main hand instance_R/animator_R";
    const std::string targetBone = "__prefab/main hand instance/main hand instance_R/hand main instance_R/Skeleton3D:Bone.008";
    auto makeFingerClip = [&](const std::string& name, const Quat& q) {
        content::AutoplayAnimation anim;
        anim.playerPath = playerPath;
        anim.animationName = name;
        anim.length = 0.05f;
        content::AutoplayTrack track;
        track.type = "rotation_3d";
        track.targetPath = targetBone;
        track.property = "rotation_quat";
        track.propKind = content::TrackProp::RotationQuat;
        track.valueWidth = 4;
        track.interpMode = 1;
        track.times = {0.0f};
        track.values = {q.x, q.y, q.z, q.w};
        track.transitions = {1.0f};
        anim.tracks.push_back(track);
        return anim;
    };
    prefabSet->animations.push_back(makeFingerClip("track_R_reset position", {0.0f, 0.0f, 0.0f, 1.0f}));
    const Quat targetPose = {0.0f, 0.3826834f, 0.0f, 0.9238795f}; // 45 deg Y bend
    prefabSet->animations.push_back(makeFingerClip("track_R_point", targetPose));

    auto prefabRuntime = std::make_unique<AutoplayRuntime>();
    prefabRuntime->bind(prefabPtr, prefabSet);
    require(prefabPtr->boundAutoplay == prefabRuntime.get(), "MP hands: prefab root boundAutoplay set");

    // Detached script wrapper mirroring MP_MainHandInstance::init().
    auto scriptWrapper = std::make_unique<Node>();
    scriptWrapper->scriptHost = handAnchorPtr;
    require(scriptWrapper->children.empty() && scriptWrapper->get_child_count() == 3,
            "MP hands: scriptHost forwards get_child_count()");

    Node* resolvedR = scriptWrapper->getNode("main hand instance_R");
    Node* resolvedL = scriptWrapper->getNode("main hand instance_L");
    require(resolvedR == handRPtr && resolvedL == handLPtr,
            "MP hands: name-based lookup immune to layout child ordering");

    Node* resolvedAnimR = resolvedR->getNode("animator_R");
    require(resolvedAnimR == animRPtr, "MP hands: animator_R resolved by name");

    // Call gd_as_anim_player with default rt = nullptr (must auto-discover prefabRuntime!).
    AnimationPlayerRef* ref = gd_as_anim_player(resolvedAnimR);
    require(ref != nullptr, "MP hands: gd_as_anim_player returned non-null");
    require(ref->runtime == prefabRuntime.get(),
            "MP hands: gd_as_anim_player selected prefab AutoplayRuntime instead of global g_autoplay");
    require(ref->path == playerPath,
            "MP hands: gd_as_anim_player resolved __prefab-relative path");

    // Execute MP_MainHandInstance::init() sequence: reset -> stop -> default_track.
    const uint32_t vBefore = fingerPtr->getTransformVersion();
    ref->play("track_R_reset position");
    ref->stop();
    resolvedR->visible = true;
    resolvedL->visible = false;
    ref->play("track_R_point");

    require(resolvedR->visible && !resolvedL->visible, "MP hands: unused opposite hand hidden");
    require(fingerPtr->getTransformVersion() != vBefore, "MP hands: finger bone transformVersion updated for skinning");
    const Quat got = fingerPtr->getLocalRotationQuaternion();
    require(std::fabs(got.y - targetPose.y) < 1e-4f && std::fabs(got.w - targetPose.w) < 1e-4f,
            "MP hands: finger bone quaternion matches default_track pose");

    // Verify destructor cleans up boundAutoplay cleanly without dangling pointers.
    prefabRuntime.reset();
    require(prefabPtr->boundAutoplay == nullptr, "MP hands: ~AutoplayRuntime clears boundAutoplay");
    g_autoplay = nullptr;
    std::printf("PASS: MP hands prefab AutoplayRuntime, name resolution & finger bone posing\n");
}

void testBuild118PerfInvariants() {
    // 1. Rigid ancestor motion (e.g. MP_Oscillate breathing on user hands main parent)
    //    must increment transformVersion_ on descendants WITHOUT changing localTransformVersion_
    //    on child mesh/bones, keeping static-posed player hands at 0.00 ms CPU skinning.
    auto parent = std::make_unique<Node>();
    parent->name = "user hands main parent";
    auto skel = std::make_unique<Node>();
    skel->name = "Skeleton3D";
    auto mesh = std::make_unique<Node>();
    mesh->name = "hand_mesh";
    auto bone = std::make_unique<Node>();
    bone->name = "Bone.001";
    bone->isBoneNode = true;
    Node* meshPtr = mesh.get();
    Node* bonePtr = bone.get();
    skel->addChild(std::move(mesh));
    skel->addChild(std::move(bone));
    parent->addChild(std::move(skel));

    const uint32_t mWorld0 = meshPtr->getTransformVersion();
    const uint32_t mLocal0 = meshPtr->getLocalTransformVersion();
    const uint32_t bWorld0 = bonePtr->getTransformVersion();
    const uint32_t bLocal0 = bonePtr->getLocalTransformVersion();

    parent->setLocalPosition({0.0f, 0.05f, 0.0f});
    require(meshPtr->getTransformVersion() != mWorld0, "Perf: rigid ancestor updates child world transformVersion_");
    require(bonePtr->getTransformVersion() != bWorld0, "Perf: rigid ancestor updates bone world transformVersion_");
    require(meshPtr->getLocalTransformVersion() == mLocal0, "Perf: rigid ancestor preserves mesh localTransformVersion_");
    require(bonePtr->getLocalTransformVersion() == bLocal0, "Perf: rigid ancestor preserves bone localTransformVersion_");

    bonePtr->setLocalRotationQuaternion({0.0f, 0.3826834f, 0.0f, 0.9238795f});
    require(bonePtr->getLocalTransformVersion() != bLocal0, "Perf: bone rotation increments bone localTransformVersion_");
    require(meshPtr->getLocalTransformVersion() == mLocal0, "Perf: bone rotation leaves sibling mesh localTransformVersion_ untouched");

    // 2. Property lookup tracking marks only script-accessed nodes while paused during layout build.
    auto root = std::make_unique<Node>();
    root->name = "Root";
    auto staticProp = std::make_unique<Node>();
    staticProp->name = "club_wall";
    Node* wallPtr = staticProp.get();
    auto scriptTarget = std::make_unique<Node>();
    scriptTarget->name = "voltmeter_arrow";
    Node* arrowPtr = scriptTarget.get();
    root->addChild(std::move(staticProp));
    root->addChild(std::move(scriptTarget));

    Node::setPropertyLookupTracking(false);
    require(root->getNode("club_wall") == wallPtr && !wallPtr->isPropertyTracked(),
            "Perf: paused lookup tracking leaves static layout node untracked");
    const uint32_t pv0 = Node::getPropertyTrackVersion();
    Node::setPropertyLookupTracking(true);
    require(root->getNode("voltmeter_arrow") == arrowPtr && arrowPtr->isPropertyTracked(),
            "Perf: active lookup tracking marks script-accessed node");
    require(Node::getPropertyTrackVersion() != pv0, "Perf: tracking increments propertyTrackVersion");
    require(!wallPtr->isPropertyTracked(), "Perf: untouched static wall remains untracked");
    Node::setPropertyLookupTracking(false);
    std::printf("PASS: Build 118 rigid-ancestor localTransformVersion & property lookup tracking\n");
}

} // namespace

int main() {
    testR1AudioStreamSlotSync();
    testR2AccountIds();
    testR3AnimationTargetCacheRecovery();
    testR6StrictAliasingSyncProperties();
    testMPHandFingerAnimations();
    testBuild118PerfInvariants();
    return 0;
}
