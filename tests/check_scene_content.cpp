#include "content/layout_loader.h"
#include "content/autoplay_loader.h"
#include "core/scene_route.h"
#include <cassert>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>

int main(int argc, char** argv) {
    if (argc != 2) return 2;
    {
        std::istringstream fixture(R"(
environment "WorldEnvironment" 1 1.26 1.46 .26 1 0 0 0 1 .91 .91 .91 0 1 3
environment_fog "WorldEnvironment" 1 .0035 .768627 .713726 .662745 1.48 0 0
camera_transform 1 0 0 0 1 0 0 0 1 0 0 0
prefab_name "Example"
speaker "Music" "track.ogg" 7.377 1 "music" 0 1 60
node3d "Caption" 1 0 0 0 1 0 0 0 1 0 0 0 1 "Label3D" "a\"b\\nc" "" 137 1 1 1 1 1 1 1 1 0.005 2 0 -6.405 0 0
material "paint" 1 1 1 1 0 0 0 1 0 0 0 1 0 ""
mesh_material "Mesh" "paint" 1
child_order "." 1 "Mesh"
mesh_surface "Mesh/Surface" "Mesh" 0
)");
        content::SceneLayout layout;
        std::string error;
        if (!content::loadSceneLayout(fixture, layout, error)) {
            std::cerr << "layout fixture: " << error << '\n'; return 1;
        }
        assert(layout.environments.size()==1 && layout.environments[0].fogEnabled);
        assert(std::abs(layout.environments[0].fogDensity-.0035f)<.000001f);
        assert(std::abs(layout.environments[0].fogEnergy-1.48f)<.00001f);
        assert(layout.prefabName == "Example");
        assert(layout.speakers.size()==1 && layout.speakers[0].bus=="music" && layout.speakers[0].looping && layout.speakers[0].maxPolyphony==60);
        assert(layout.nodes.size() == 1 && layout.nodes[0].text == "a\"b\nc");
        assert(layout.nodes[0].fontSize == 137 && layout.nodes[0].horizontalAlignment == 2 && layout.nodes[0].verticalAlignment == 0);
        assert(std::abs(layout.nodes[0].lineSpacing + 6.405f) < 0.0001f);
        assert(layout.materials.size() == 1 && layout.materialLinks.size() == 1);
        assert(layout.childOrders.size() == 1 && layout.surfaces.size() == 1);
    }
    const std::filesystem::path contentRoot(argv[1]);
    for (const char* name : {"menu", "main", "death", "win", "heaven"}) {
        const std::string scene(name);
        content::SceneLayout layout;
        content::AutoplaySet animations;
        std::string error;
        if (!content::loadSceneLayoutFromFile((contentRoot / "scenes" / (scene + ".layout")).string(), layout, error)) {
            std::cerr << scene << ": " << error << '\n'; return 1;
        }
        if (!content::loadAutoplaySetFromFile((contentRoot / "scenes" / (scene + ".autoplay")).string(), animations, error)) {
            std::cerr << scene << ": " << error << '\n'; return 1;
        }
        for (const auto& mesh : layout.instances) {
            if (!std::filesystem::exists(contentRoot / "assets/meshes" / mesh.meshFile)) {
                std::cerr << scene << ": missing mesh " << mesh.meshFile << '\n'; return 1;
            }
        }
        if (singlePlayerLayout("res://scenes/" + scene + ".tscn") != scene + ".layout") return 1;
        if (scene == "main") {
            bool sawDealer = false, sawYou = false;
            for (const auto& n : layout.nodes) {
                if (n.path == "ui parent_shooting decision/text dealer") {
                    assert(n.text == "DEALER" && std::abs(n.transparency - 1.0f) < 1e-4f);
                    sawDealer = true;
                } else if (n.path == "ui parent_shooting decision/text you") {
                    assert(n.text == "YOU" && std::abs(n.transparency - 1.0f) < 1e-4f);
                    sawYou = true;
                }
            }
            assert(sawDealer && sawYou);
            int opaqueHatches = 0;
            bool sawTransparentIntakeUi = false;
            for (const auto& mr : layout.meshRender) {
                if (mr.path == "tabletop parent/main tabletop/compartments parent/compartment enemy_briefcase/__surface_2" ||
                    mr.path == "tabletop parent/main tabletop/compartments parent/compartment user_briefcase/__surface_1" ||
                    mr.path == "tabletop parent/main tabletop/compartments parent/compartment user_briefcase/compartment user_briefcase2/__surface_2") {
                    assert(mr.materialTransparency == 0);
                    ++opaqueHatches;
                } else if (mr.path.find("/3d ui_briefcase intake") != std::string::npos) {
                    assert(mr.materialTransparency == 1);
                    sawTransparentIntakeUi = true;
                }
            }
            assert(opaqueHatches == 3 && sawTransparentIntakeUi);
            std::string cupMesh;
            for (const auto& inst : layout.instances) {
                if (inst.path == "backroom visual parent/cup") { cupMesh = inst.meshFile; break; }
            }
            assert(!cupMesh.empty());
            std::ifstream cf(contentRoot / "assets/meshes" / cupMesh, std::ios::binary);
            assert(cf.good());
            uint8_t hdr[8]{};
            cf.read(reinterpret_cast<char*>(hdr), 8);
            const uint32_t vcount = (uint32_t(hdr[0]) << 24) | (uint32_t(hdr[1]) << 16) | (uint32_t(hdr[2]) << 8) | hdr[3];
            assert(vcount > 0);
            cf.seekg(32, std::ios::beg);
            uint8_t minC = 255, maxC = 0;
            for (uint32_t i = 0; i < vcount; ++i) {
                uint8_t vbuf[36]{};
                cf.read(reinterpret_cast<char*>(vbuf), 36);
                if (vbuf[32] < minC) minC = vbuf[32];
                if (vbuf[32] > maxC) maxC = vbuf[32];
            }
            assert(minC <= 16 && maxC >= 240);
        }
        std::cout << scene << ": " << layout.instances.size() << " meshes, "
                  << animations.animations.size() << " animations; PASS\n";
    }
    if (!singlePlayerLayout("res://scenes/main_multiplayer.tscn").empty()) return 1;
    if (!singlePlayerLayout("res://scenes/missing.tscn").empty()) return 1;
    if (singlePlayerLayout("", "main.layout") != "main.layout") return 1;
}
