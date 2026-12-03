#include "core/input_singleton.h"
#include <cassert>
#include <memory>
#include <vector>
#include <iostream>

int main() {
    InputSingleton input;
    for(int scene=0;scene<128;++scene) {
        const std::string path="textures/scene_"+std::to_string(scene)+"/cursor hover.gxt";
        {
            auto image=std::make_unique<CompressedTexture2D>(path);
            input.set_custom_mouse_cursor(image.get(),0,{9,2});
        }
        // Scene-owned descriptors are gone before the next visible cursor draw.
        std::vector<std::string> churn(128,std::string(64,'x'));
        assert(input.custom_cursor && input.custom_cursor->sourcePath==path);
        assert(input.cursor_hotspot.x==9 && input.cursor_hotspot.y==2);
        auto copied=input;
        input.set_custom_mouse_cursor(nullptr);
        assert(!input.custom_cursor && copied.custom_cursor->sourcePath==path);
    }
    std::cout<<"PASS: custom cursor resource survives scene teardown and reset\n";
}
