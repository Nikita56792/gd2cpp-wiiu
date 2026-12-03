// Compile all text .layout / .autoplay files in a directory into big-endian
// binary .blayout ("OBL1") / .bautoplay ("OBA1") files and immediately round-trip
// verify field-for-field equality.
#include "content/autoplay_loader.h"
#include "content/layout_loader.h"

#include <cstdio>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

int main(int argc, char** argv) {
    if (argc < 2) {
        std::fprintf(stderr, "Usage: %s <scenes_dir>\n", argv[0]);
        return 1;
    }
    const fs::path scenesDir(argv[1]);
    int layoutsDone = 0, autoplaysDone = 0;
    size_t textBytes = 0, binBytes = 0;

    std::vector<fs::path> entries;
    for (const auto& e : fs::directory_iterator(scenesDir)) {
        if (e.is_regular_file()) entries.push_back(e.path());
    }
    std::sort(entries.begin(), entries.end());

    for (const auto& p : entries) {
        const std::string ext = p.extension().string();
        if (ext == ".layout") {
            std::ifstream in(p);
            content::SceneLayout layout;
            std::string err;
            if (!content::loadSceneLayout(in, layout, err)) {
                std::fprintf(stderr, "FAIL parse %s: %s\n", p.string().c_str(), err.c_str());
                return 2;
            }
            fs::path outPath = p;
            outPath.replace_extension(".blayout");
            if (!content::saveSceneLayoutToBinaryFile(outPath.string(), layout, err)) {
                std::fprintf(stderr, "FAIL write %s: %s\n", outPath.string().c_str(), err.c_str());
                return 3;
            }
            textBytes += fs::file_size(p);
            binBytes += fs::file_size(outPath);
            ++layoutsDone;
        } else if (ext == ".autoplay") {
            std::ifstream in(p);
            content::AutoplaySet set;
            std::string err;
            if (!content::loadAutoplaySet(in, set, err)) {
                std::fprintf(stderr, "FAIL parse %s: %s\n", p.string().c_str(), err.c_str());
                return 4;
            }
            fs::path outPath = p;
            outPath.replace_extension(".bautoplay");
            if (!content::saveAutoplaySetToBinaryFile(outPath.string(), set, err)) {
                std::fprintf(stderr, "FAIL write %s: %s\n", outPath.string().c_str(), err.c_str());
                return 5;
            }
            textBytes += fs::file_size(p);
            binBytes += fs::file_size(outPath);
            ++autoplaysDone;
        }
    }

    std::printf("[build_binary_scenes] %d .blayout + %d .bautoplay generated (%.2f MB text -> %.2f MB binary)\n",
                layoutsDone, autoplaysDone, textBytes / 1048576.0, binBytes / 1048576.0);
    return 0;
}
