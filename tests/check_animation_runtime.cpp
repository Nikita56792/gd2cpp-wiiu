#include "scene/autoplay_runtime.h"
#include <cassert>
#include <iostream>
#include <fstream>
AutoplayRuntime* g_autoplay = nullptr;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }

content::AutoplayAnimation animation(const std::string& name, float start, float end) {
    content::AutoplayAnimation a;
    a.playerPath = "animator"; a.animationName = name; a.length = 1;
    content::AutoplayTrack t;
    t.type = "value"; t.targetPath = "target"; t.property = "position";
    t.valueWidth = 3; t.times = {0, 1}; t.values = {start, 0, 0, end, 0, 0};
    a.tracks.push_back(t);
    return a;
}
void checkExportedAnimation(const char* path) {
    content::AutoplaySet clips;
    std::string error;
    assert(content::loadAutoplaySetFromFile(path, clips, error));
    Node root;
    auto clock = std::make_unique<Node>();
    clock->name = "Clock";
    Node* node = clock.get();
    root.addChild(std::move(clock));
    auto animator = std::make_unique<Node>();
    animator->name = "AnimationPlayer";
    root.addChild(std::move(animator));

    AutoplayRuntime runtime;
    g_autoplay = &runtime;
    runtime.bind(&root, clips);
    AnimationPlayerRef player{"AnimationPlayer"};
    AnimationPlayerRef observer{"AnimationPlayer"};
    int finished = 0;
    int methodCalls = 0;
    runtime.onMethodCall = [&](const auto& target, const auto& method, const auto& arguments) {
        assert(target == "Timer" && method == "stop" && arguments == "[]");
        ++methodCalls;
    };
    assert(observer.connect_finished([&](const std::string& name) {
        assert(name == "demo" && !observer.is_playing());
        ++finished;
    }, true));
    player.play("demo");
    assert(!node->visible);
    player.speed_scale = 0;
    runtime.process(0.25f);
    assert(node->position.x == 0 && finished == 0);
    player.speed_scale = 2;
    assert(static_cast<float>(observer.speed_scale) == 2);
    runtime.process(0.25f);
    // Godot ease(0.5, 0.5) = 0.75.
    assert(std::abs(node->position.x - 3.0f) < 0.0001f && !node->visible);
    node->setVisible(true); // An intervening script write survives until next discrete key.
    runtime.process(0.125f);
    assert(node->visible && methodCalls == 1);
    node->setVisible(false);
    runtime.process(0.125f);
    assert(node->position.x == 4 && node->visible && finished == 0);
    runtime.process(0.5f);
    assert(finished == 1 && methodCalls == 1);
    player.play("demo");
    runtime.process(1.0f);
    assert(finished == 1);
    g_autoplay = nullptr;
}

void checkMirroredViews() {
    Node root;
    auto first=std::make_unique<Node>(); first->name="target"; Node* fp=first.get(); root.addChild(std::move(first));
    auto second=std::make_unique<Node>(); second->name="other"; Node* tp=second.get(); root.addChild(std::move(second));
    auto primary=animation("shoot fp",0,10); primary.playerPath="fp";
    auto mirror=animation("shoot tp",0,20); mirror.playerPath="tp"; mirror.tracks[0].targetPath="other";
    content::AutoplayMethodCall outcome; outcome.targetPath="target"; outcome.method="ShootingOutcome"; outcome.argsRaw="[]"; outcome.time=.4f;
    primary.methodCalls.push_back(outcome); outcome.time=.6f; mirror.methodCalls.push_back(outcome);
    outcome.method="ShowThirdPersonHands"; outcome.time=.8f; mirror.methodCalls.push_back(outcome);
    content::AutoplayAudioCall sound; sound.targetPath="speaker"; sound.streamPath="shot"; sound.time=.4f;
    primary.audioCalls.push_back(sound); sound.time=.6f; mirror.audioCalls.push_back(sound);
    content::AutoplaySet set; set.animations={primary,mirror};
    AutoplayRuntime runtime; runtime.bind(&root,set);
    int outcomes=0,visualEvents=0,audio=0;
    runtime.onMethodCall=[&](const auto&,const auto& method,const auto&) { if(method=="ShootingOutcome") ++outcomes; else ++visualEvents; };
    runtime.onAudioCall=[&](const auto&,const auto&,float,float) { ++audio; };
    runtime.playAnimation("fp","shoot fp");
    runtime.playAnimation("tp","shoot tp",true,"fp","shoot fp");
    runtime.process(1);
    assert(outcomes==1 && audio==1 && visualEvents==1);
    assert(fp->position.x==10 && tp->position.x==20);
    std::cout<<"PASS: two viewpoint animations, one shot/ammo event and sound, distinct TP visual events retained\n";
}

void checkSharedViewPose() {
    Node root;auto gun=std::make_unique<Node>();gun->name="target";Node* node=gun.get();root.addChild(std::move(gun));
    auto fp=animation("return fp",0,10);fp.playerPath="fp";
    auto tp=animation("return tp",20,40);tp.playerPath="tp";
    content::AutoplaySet set;set.animations={fp,tp};AutoplayRuntime runtime;runtime.bind(&root,set);
    runtime.playAnimation("fp","return fp");runtime.playAnimation("tp","return tp",true,"fp","return fp");
    runtime.process(.5f);
    assert(std::abs(node->position.x-5)<.001f);
    runtime.applyMirroredPose(true);
    assert(std::abs(node->getGlobalTransformCached().m[12]-30)<.001f);
    assert(std::abs(node->position.x-5)<.001f);
    runtime.applyMirroredPose(false);assert(std::abs(node->getGlobalTransformCached().m[12]-5)<.001f);
    runtime.process(.5f);runtime.applyMirroredPose(true);assert(std::abs(node->getGlobalTransform().m[12]-40)<.001f);
    runtime.clearMirroredPose();assert(std::abs(node->getGlobalTransform().m[12]-10)<.001f);
    std::cout<<"PASS: shared shotgun retains independent FP/TP return trajectories, gameplay pose, cached transforms and final pose\n";
}

void checkSharedViewVisibility() {
    // Regression for MP money briefcase disappearing at t=2.83s on winner's FP view
    // when TP animation hides the shared machine briefcase to swap to TP detached briefcase.
    Node root;
    auto briefcase = std::make_unique<Node>(); briefcase->name = "briefcase"; briefcase->visible = false;
    Node* bc = briefcase.get(); root.addChild(std::move(briefcase));
    auto tpDetached = std::make_unique<Node>(); tpDetached->name = "tp_briefcase"; tpDetached->visible = false;
    Node* tpBc = tpDetached.get(); root.addChild(std::move(tpDetached));

    content::AutoplayAnimation fp;
    fp.playerPath = "fp"; fp.animationName = "receive fp"; fp.length = 6.8f;
    content::AutoplayTrack fpVis;
    fpVis.type = "value"; fpVis.targetPath = "briefcase"; fpVis.property = "visible";
    fpVis.valueWidth = 1; fpVis.updateMode = 1; fpVis.times = {0.0f, 5.17f}; fpVis.values = {1.0f, 0.0f};
    fp.tracks.push_back(fpVis);

    content::AutoplayAnimation tp;
    tp.playerPath = "tp"; tp.animationName = "receive tp"; tp.length = 6.8f;
    content::AutoplayTrack tpVis;
    tpVis.type = "value"; tpVis.targetPath = "briefcase"; tpVis.property = "visible";
    tpVis.valueWidth = 1; tpVis.updateMode = 1; tpVis.times = {0.0f, 2.83f, 5.17f}; tpVis.values = {1.0f, 0.0f, 0.0f};
    tp.tracks.push_back(tpVis);
    content::AutoplayTrack tpDetVis;
    tpDetVis.type = "value"; tpDetVis.targetPath = "tp_briefcase"; tpDetVis.property = "visible";
    tpDetVis.valueWidth = 1; tpDetVis.updateMode = 1; tpDetVis.times = {0.0f, 2.83f, 5.26f}; tpDetVis.values = {0.0f, 1.0f, 0.0f};
    tp.tracks.push_back(tpDetVis);

    content::AutoplaySet set; set.animations = {fp, tp};
    AutoplayRuntime runtime; runtime.bind(&root, set);
    runtime.playAnimation("fp", "receive fp");
    runtime.playAnimation("tp", "receive tp", true, "fp", "receive fp");

    // At t=1.0s: both FP and TP see shared briefcase, TP detached hidden.
    runtime.process(1.0f);
    assert(bc->visible && bc->isRenderVisible() && !tpBc->visible);
    runtime.applyMirroredPose(true);
    assert(bc->isRenderVisible() && !tpBc->visible);
    runtime.applyMirroredPose(false);
    assert(bc->isRenderVisible());

    // At t=3.0s (> 2.83s): FP still sees shared briefcase, TP hides shared briefcase and shows tp_briefcase.
    runtime.process(2.0f);
    assert(bc->visible && bc->isRenderVisible() && tpBc->visible);
    runtime.applyMirroredPose(true);
    assert(!bc->isRenderVisible() && tpBc->isRenderVisible());
    runtime.applyMirroredPose(false);
    assert(bc->isRenderVisible());

    // At t=5.5s (> 5.17s): both hide shared briefcase.
    runtime.process(2.5f);
    assert(!bc->visible && !bc->isRenderVisible() && !tpBc->visible);
    runtime.clearMirroredPose();
    std::cout << "PASS: mirrored FP/TP briefcase visibility keeps shared briefcase visible in FP and swapped in TP\n";
}

int main(int argc, char** argv) {
    checkMirroredViews();
    checkSharedViewPose();
    checkSharedViewVisibility();
    if (argc == 4 && std::string(argv[1]) == "--curves") {
        content::AutoplaySet clips;
        std::string error;
        assert(content::loadAutoplaySetFromFile(argv[2], clips, error));
        Node root;
        auto target = std::make_unique<Node>(); target->name = "target";
        Node* node = target.get(); root.addChild(std::move(target));
        AutoplayRuntime runtime; runtime.bind(&root, clips);
        std::ifstream samples(argv[3]);
        std::string mode; float time, expected; int count = 0;
        while (samples >> mode >> time >> expected) {
            runtime.playAnimation("AnimationPlayer", mode, true);
            runtime.seekPlayer("AnimationPlayer", time, true);
            const float actual = mode == "bezier" ? node->rotation_degrees.y * 0.017453292519943295f : node->position.x;
            if (std::abs(actual - expected) > 0.0002f) {
                std::cerr << mode << " at " << time << ": " << actual << " != " << expected << '\n';
                return 1;
            }
            ++count;
        }
        assert(count == 693);
        std::cout << "PASS: 693 Godot reference samples (cubic, cyclic, Bezier)\n";
        return 0;
    }
    if (argc == 2) {
        checkExportedAnimation(argv[1]);
        std::cout << "PASS: strict export, load, easing, discrete keys, speed, completion signal\n";
        return 0;
    }
    Node root;
    auto target = std::make_unique<Node>(); target->name = "target";
    Node* node = target.get(); root.addChild(std::move(target));
    AutoplayRuntime runtime;
    g_autoplay = &runtime;
    content::AutoplaySet clips;
    clips.animations = {animation("first", 0, 10), animation("second", 10, 20)};
    runtime.bind(&root, clips);
    AnimationPlayerRef player{"animator"};
    player.play("first");
    assert(player.is_playing());
    assert(player.get_animation("first")->length == 1);
    player.queue("second");
    runtime.process(0.5f);
    assert(std::abs(node->position.x - 5) < 0.001f);
    player.pause(); runtime.process(0.25f);
    assert(!player.is_playing());
    assert(std::abs(node->position.x - 5) < 0.001f);
    player.play(); runtime.process(0.5f);
    assert(runtime.isPlaying("animator", "second"));
    runtime.process(0.5f);
    assert(std::abs(node->position.x - 15) < 0.001f);
    player.seek(0.8f, true);
    assert(std::abs(node->position.x - 18) < 0.001f);
    player.stop(); assert(!player.is_playing());

    // Method tracks can replace their own animation. Never invalidate an active
    // vector reference while dispatching it (a common shotgun/intro transition).
    clips.animations[0].methodCalls.push_back({"manager", 0.5f, "replace", "[]"});
    runtime.bind(&root, clips);
    int calls = 0;
    runtime.onMethodCall = [&](const auto&, const auto&, const auto&) {
        ++calls; player.play("second");
    };
    player.play("first"); runtime.process(0.6f);
    assert(calls == 1 && runtime.isPlaying("animator", "second"));
    runtime.process(0.5f);
    assert(std::abs(node->position.x - 15) < 0.001f);
    std::cout << "PASS: clip lengths, queue, pause/resume, seek, replacement in method callback\n";
}
