#include "content/asset_pack.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <set>
#include <string>
#include <unordered_set>
#include <vector>

namespace fs = std::filesystem;

namespace {

void require(bool cond, const std::string& msg) {
    if (!cond) {
        std::cerr << "FAIL: " << msg << "\n";
        std::exit(1);
    }
}

std::vector<uint8_t> readDiskFile(const fs::path& p) {
    std::ifstream in(p, std::ios::binary | std::ios::ate);
    require(in.is_open(), "unable to open file: " + p.string());
    const std::streamsize sz = in.tellg();
    in.seekg(0, std::ios::beg);
    std::vector<uint8_t> buf(static_cast<size_t>(sz));
    if (sz > 0) {
        require(static_cast<bool>(in.read(reinterpret_cast<char*>(buf.data()), sz)),
                "short read file: " + p.string());
    }
    return buf;
}

std::string toLower(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

void testLz4EdgeCases() {
    size_t outSize = 999;

    // Empty block
    require(content::lz4DecompressBlock(nullptr, 0, nullptr, 0, outSize) && outSize == 0,
            "empty LZ4 block should succeed");
    uint8_t dummy = 0;
    require(!content::lz4DecompressBlock(&dummy, 1, nullptr, 0, outSize),
            "non-empty input with zero dstCap must fail");
    require(!content::lz4DecompressBlock(nullptr, 1, &dummy, 1, outSize),
            "null src with non-zero srcLen must fail");

    // Literal-only block (5 literals)
    {
        const uint8_t src[] = {0x50, 'H', 'e', 'l', 'l', 'o'};
        uint8_t dst[5]{};
        require(content::lz4DecompressBlock(src, sizeof(src), dst, sizeof(dst), outSize),
                "5-byte literal block must decode");
        require(outSize == 5 && std::memcmp(dst, "Hello", 5) == 0,
                "5-byte literal block payload mismatch");
    }

    // Long literal (>= 15) + overlapping match (offset=1, len=18 -> token low nibble 14 = 18-4)
    {
        std::vector<uint8_t> src;
        src.push_back(0xFE); // lit=15+add, match=14+4=18
        src.push_back(1);    // lit = 16 bytes
        for (int i = 0; i < 16; ++i) src.push_back(static_cast<uint8_t>('A' + i));
        src.push_back(1);    // offset LSB = 1 (repeat 'P' 18 times)
        src.push_back(0);    // offset MSB = 0

        uint8_t dst[34]{};
        require(content::lz4DecompressBlock(src.data(), src.size(), dst, sizeof(dst), outSize),
                "long literal + RLE match must decode");
        require(outSize == 34, "unexpected decoded size for RLE block");
        for (int i = 0; i < 16; ++i) require(dst[i] == static_cast<uint8_t>('A' + i), "literal byte mismatch");
        for (int i = 16; i < 34; ++i) require(dst[i] == 'P', "RLE match byte mismatch");

        // Destination buffer too small
        uint8_t smallDst[33]{};
        require(!content::lz4DecompressBlock(src.data(), src.size(), smallDst, sizeof(smallDst), outSize),
                "overflowing dstCap must fail");
    }

    // Malformed / truncated blocks must return false without OOB access
    {
        uint8_t dst[64]{};
        // Truncated literal length extension
        const uint8_t truncLitExt[] = {0xF0};
        require(!content::lz4DecompressBlock(truncLitExt, sizeof(truncLitExt), dst, sizeof(dst), outSize),
                "truncated literal extension must fail");
        // Truncated literal body
        const uint8_t truncLit[] = {0x40, 'a', 'b'};
        require(!content::lz4DecompressBlock(truncLit, sizeof(truncLit), dst, sizeof(dst), outSize),
                "truncated literal body must fail");
        // Zero match offset
        const uint8_t zeroOff[] = {0x10, 'a', 0x00, 0x00};
        require(!content::lz4DecompressBlock(zeroOff, sizeof(zeroOff), dst, sizeof(dst), outSize),
                "zero offset must fail");
        // Match offset larger than decoded output so far
        const uint8_t badOff[] = {0x10, 'a', 0x02, 0x00};
        require(!content::lz4DecompressBlock(badOff, sizeof(badOff), dst, sizeof(dst), outSize),
                "out-of-range match offset must fail");
        // Truncated 1-byte offset
        const uint8_t truncOff[] = {0x10, 'a', 0x01};
        require(!content::lz4DecompressBlock(truncOff, sizeof(truncOff), dst, sizeof(dst), outSize),
                "truncated match offset must fail");
        // Truncated match length extension
        const uint8_t truncMatchExt[] = {0x1F, 'a', 0x01, 0x00};
        require(!content::lz4DecompressBlock(truncMatchExt, sizeof(truncMatchExt), dst, sizeof(dst), outSize),
                "truncated match extension must fail");
    }

    std::printf("[asset_pack] LZ4 edge cases PASS\n");
}

void verifyPackAgainstDir(const content::AssetPack& pack,
                          const char* name,
                          const std::vector<fs::path>& files) {
    require(pack.isOpen(), std::string(name) + " is not open");
    require(pack.entryCount() == files.size(),
            std::string(name) + " entry count mismatch: pack=" + std::to_string(pack.entryCount()) +
            " disk=" + std::to_string(files.size()));

    std::vector<std::pair<uint64_t, fs::path>> ordered;
    ordered.reserve(files.size());
    std::set<uint64_t> seenOffsets;
    for (const fs::path& p : files) {
        const std::string key = p.filename().string();
        const uint64_t off = pack.offsetOf(key);
        require(off != std::numeric_limits<uint64_t>::max(),
                std::string(name) + " missing key: " + key);
        require(seenOffsets.insert(off).second,
                std::string(name) + " duplicate offset for key: " + key);
        ordered.emplace_back(off, p);
    }

    // Read in ascending pack offset order (exercising sequential readRawRange + gap skip + LZ4)
    std::sort(ordered.begin(), ordered.end(),
              [](const auto& a, const auto& b) { return a.first < b.first; });

    size_t totalBytes = 0;
    size_t lz4Entries = 0;
    std::vector<uint8_t> unpacked;
    for (const auto& item : ordered) {
        const fs::path& p = item.second;
        const std::string key = p.filename().string();
        const auto* ent = pack.find(key);
        require(ent != nullptr, std::string(name) + " find failed: " + key);
        if ((ent->flags & content::AssetPack::kFlagLz4) != 0u) ++lz4Entries;
        require(pack.readBytes(*ent, unpacked),
                std::string(name) + " readBytes failed: " + key);
        const std::vector<uint8_t> disk = readDiskFile(p);
        require(unpacked.size() == disk.size() &&
                (disk.empty() || std::memcmp(unpacked.data(), disk.data(), disk.size()) == 0),
                std::string(name) + " byte mismatch for: " + key);
        totalBytes += disk.size();
    }
    std::printf("[asset_pack] %s: %zu/%zu entries (%zu LZ4, %.2f MB raw) 100%% bit-exact PASS\n",
                name, ordered.size(), files.size(), lz4Entries,
                static_cast<double>(totalBytes) / (1024.0 * 1024.0));
}

} // namespace

int main(int argc, char** argv) {
    testLz4EdgeCases();

    const fs::path assetsDir = (argc > 1) ? fs::path(argv[1]) : fs::path("ports/wiiu/content/assets");
    content::AssetPackRegistry reg;
    reg.openFromAssetsDir(assetsDir.string());

    std::vector<fs::path> meshFiles;
    for (const auto& e : fs::directory_iterator(assetsDir / "meshes")) {
        if (e.is_regular_file() && toLower(e.path().extension().string()) == ".mesh") {
            meshFiles.push_back(e.path());
        }
    }

    std::vector<fs::path> skinFiles;
    for (const auto& e : fs::directory_iterator(assetsDir / "skins")) {
        if (e.is_regular_file() && toLower(e.path().extension().string()) == ".skin") {
            skinFiles.push_back(e.path());
        }
    }

    std::vector<fs::path> fontFiles;
    for (const auto& e : fs::directory_iterator(assetsDir / "fonts")) {
        if (!e.is_regular_file()) continue;
        const std::string ext = toLower(e.path().extension().string());
        if (ext == ".r8" || ext == ".fontatlas") {
            fontFiles.push_back(e.path());
        }
    }

    std::unordered_set<std::string> gxtStems;
    for (const auto& e : fs::directory_iterator(assetsDir / "textures")) {
        if (e.is_regular_file() && toLower(e.path().extension().string()) == ".gxt") {
            gxtStems.insert(toLower(e.path().stem().string()));
        }
    }
    std::vector<fs::path> texFiles;
    for (const auto& e : fs::directory_iterator(assetsDir / "textures")) {
        if (!e.is_regular_file()) continue;
        const std::string ext = toLower(e.path().extension().string());
        const std::string stem = toLower(e.path().stem().string());
        if (ext == ".gxt" || ((ext == ".bmp" || ext == ".tga") && gxtStems.count(stem) == 0u)) {
            texFiles.push_back(e.path());
        }
    }

    verifyPackAgainstDir(reg.meshes, "meshes.pack", meshFiles);
    verifyPackAgainstDir(reg.skins, "skins.pack", skinFiles);
    verifyPackAgainstDir(reg.fonts, "fonts.pack", fontFiles);
    verifyPackAgainstDir(reg.textures, "textures.pack", texFiles);
    std::printf("PASS: all OBPK v2 asset pack checks passed\n");
    return 0;
}
