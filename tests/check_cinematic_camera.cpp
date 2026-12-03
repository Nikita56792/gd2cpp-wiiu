#include "scene/cinematic_camera.h"
#include "scene/mp_view_visibility.h"
#include "scene/autoplay_runtime.h"
#include "content/autoplay_loader.h"
#include "content/layout_loader.h"
#include <cassert>
#include <cmath>
#include <iostream>
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
AutoplayRuntime* g_autoplay = nullptr;
int main(int argc, char** argv) {
    assert(argc == 2);
    content::SceneLayout layout; std::string error;
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/mp_main.layout", layout, error));
    std::string introCamera;
    for (const auto& manager : layout.managers)
        for (const auto& binding : manager.bindings)
            if (binding.field == "camera_intro" && !binding.stringValues.empty())
                introCamera = binding.stringValues.front();
    assert(!introCamera.empty());
    unsigned directional=0;
    for (const auto& light : layout.lights) if (light.directional) ++directional;
    assert(directional==2);
    assert(!layout.environments.empty() && !layout.environments[0].skyTexture.empty());
    assert(std::abs(layout.environments[0].skyEnergy-.26f)<1e-6f);
    bool sourceOutroSky=false;
    for(const auto& env:layout.environments)
        if(env.skyTexture=="@source_mp_sky") {
            assert(std::abs(env.skyEnergy-.26f)<1e-6f);
            assert(std::abs(env.skyRotation.y+2.60927f)<1e-5f);
            sourceOutroSky=true;
        }
    assert(sourceOutroSky);
    content::SceneLayout player;
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/prefab_user_instance_main_1.layout",player,error));
    unsigned colors=0;
    for (const auto& manager : player.managers) for (const auto& binding : manager.bindings)
        if (binding.field=="color_min" || binding.field=="color_max") {
            Color value; assert(!binding.stringValues.empty() && content::parseSceneColor(binding.stringValues[0],value));
            assert(value.r==0 && value.g==0 && value.b==0);
            assert(value.a==(binding.field=="color_min" ? 0 : 1)); ++colors;
        }
    assert(colors==2);
    Color invalid; assert(!content::parseSceneColor("Color(0,0,0,garbage)",invalid));
    assert(!content::parseSceneColor("",invalid));
    Node root;
    auto camera=std::make_unique<Node>(); camera->name=introCamera;
    Node* ref=camera.get(); root.addChild(std::move(camera));
    ref->current=true; assert(activeCinematicCamera(&root)==ref);
    ref->current=false; assert(activeCinematicCamera(&root)==nullptr);
    assert(activeCinematicCamera(nullptr)==nullptr);
    Node avatar;
    auto fp=std::make_unique<Node>();fp->name="user first person view";
    auto tp=std::make_unique<Node>();tp->name="user third person view";
    Node* fpRef=fp.get();Node* tpRef=tp.get();
    avatar.addChild(std::move(fp));avatar.addChild(std::move(tp));
    applyPlayerViewVisibility(&avatar,true);
    assert(fpRef->viewVisible && !tpRef->viewVisible);
    applyPlayerViewVisibility(&avatar,false);
    assert(!fpRef->viewVisible && tpRef->viewVisible);
    fpRef->visible=false;
    applyPlayerViewVisibility(&avatar,true);
    assert(!fpRef->visible && fpRef->viewVisible && !tpRef->viewVisible);
    applyPlayerViewVisibility(nullptr,true);

    // Verify dual-screen MP intro camera shares the street path until the hatch
    // and splits smoothly to each player's authored socket pose without teleport.
    content::AutoplaySet mpAutoplay;
    assert(content::loadAutoplaySetFromFile(std::string(argv[1]) + "/scenes/mp_main.autoplay", mpAutoplay, error));
    AutoplayRuntime rt;
    rt.bind(&root, mpAutoplay);
    const std::string introPlayer = "standalone managers/global animations/intro animator";
    assert(rt.playAnimation(introPlayer, "global intro socket 3", true));
    rt.process(5.0f);
    float t5 = -1.0f;
    assert(rt.activeOrFinishedTimeWithPrefix(introPlayer, "global intro socket ", t5));
    assert(std::abs(t5 - 5.0f) < 1e-4f);
    Node drcCam;
    assert(rt.sampleAnimationToNode(introPlayer, "global intro socket 1", t5, drcCam));
    // Before the hatch (t=5s): TV (global camera) and DRC (socket 1) share identical pose.
    assert(std::abs(ref->position.x - drcCam.position.x) < 1e-3f);
    assert(std::abs(ref->position.y - drcCam.position.y) < 1e-3f);
    assert(std::abs(ref->position.z - drcCam.position.z) < 1e-3f);
    assert(std::abs(ref->fov - drcCam.fov) < 1e-3f);

    // After the hatch (t=13.5s): TV and DRC diverge cleanly toward sockets 3 and 1.
    rt.process(8.5f);
    float t135 = -1.0f;
    assert(rt.activeOrFinishedTimeWithPrefix(introPlayer, "global intro socket ", t135));
    assert(std::abs(t135 - 13.5f) < 1e-4f);
    assert(rt.sampleAnimationToNode(introPlayer, "global intro socket 1", t135, drcCam));
    const float dx = ref->position.x - drcCam.position.x;
    const float dz = ref->position.z - drcCam.position.z;
    assert(std::sqrt(dx * dx + dz * dz) > 10.0f);

    // After clip completion (t=15.08s + 0.5s hold before SwapCamera): still returns clip end
    // and lands each screen cleanly on its own socket pose (socket 3: z=-14.19, socket 1: z=+14.19).
    rt.process(2.08f);
    float tEnd = -1.0f;
    assert(rt.activeOrFinishedTimeWithPrefix(introPlayer, "global intro socket ", tEnd));
    assert(std::abs(tEnd - 15.08f) < 1e-2f);
    assert(rt.sampleAnimationToNode(introPlayer, "global intro socket 1", tEnd, drcCam));
    assert(std::abs(ref->position.z + 14.19f) < 0.05f);
    assert(std::abs(drcCam.position.z - 14.19f) < 0.05f);
    assert(std::abs(ref->position.y - 8.56f) < 0.05f);
    assert(std::abs(drcCam.position.y - 8.56f) < 0.05f);

    std::cout << "PASS: authored multiplayer cinematic camera overrides personal views only during intro/outro, splits per-socket after hatch without teleport; source moon/sun, full sky and black/transparent death colors survive export\n";
}
