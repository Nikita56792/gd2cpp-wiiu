// Host tool for building scene-grouped OBPK v2 asset packs with raw LZ4 block
// compression and mandatory roundtrip decompression verification.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

inline uint32_t readU32LE(const uint8_t* p) {
    return uint32_t(p[0]) | (uint32_t(p[1]) << 8) | (uint32_t(p[2]) << 16) | (uint32_t(p[3]) << 24);
}

inline void writeU16LE(std::vector<uint8_t>& out, uint16_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

inline void writeU32BE(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
}

inline void writeU64BE(std::vector<uint8_t>& out, uint64_t v) {
    writeU32BE(out, static_cast<uint32_t>(v >> 32));
    writeU32BE(out, static_cast<uint32_t>(v & 0xFFFFFFFFu));
}

void writeLz4Length(std::vector<uint8_t>& out, size_t len) {
    while (len >= 255u) {
        out.push_back(255u);
        len -= 255u;
    }
    out.push_back(static_cast<uint8_t>(len));
}

void compressLz4Block(const uint8_t* src, size_t srcSize, std::vector<uint8_t>& dst) {
    dst.clear();
    if (srcSize == 0) return;
    dst.reserve(srcSize + srcSize / 255u + 16u);

    constexpr size_t kMinMatch = 4u;
    constexpr size_t kMfLimit = 12u;
    constexpr size_t kLastLiterals = 5u;
    constexpr size_t kMaxDistance = 65535u;
    constexpr size_t kHashBits = 16u;
    constexpr size_t kHashSize = 1u << kHashBits;
    constexpr size_t kChainMask = 0xFFFFu;
    constexpr size_t kMaxProbes = 48u;

    if (srcSize < kMfLimit + 1u) {
        size_t litLen = srcSize;
        uint8_t token = static_cast<uint8_t>(std::min<size_t>(litLen, 15u) << 4);
        dst.push_back(token);
        if (litLen >= 15u) writeLz4Length(dst, litLen - 15u);
        dst.insert(dst.end(), src, src + srcSize);
        return;
    }

    // LZ4-HC hash chain (head + circular 64K prev links) + 1-byte lazy match evaluation.
    // Produces 100% standard raw LZ4 blocks with zero runtime decompression penalty.
    std::vector<uint32_t> head(kHashSize, 0xFFFFFFFFu);
    std::vector<uint32_t> chain(65536u, 0xFFFFFFFFu);
    auto hash4 = [](uint32_t v) -> uint32_t {
        return (v * 2654435761u) >> (32u - kHashBits);
    };

    const size_t matchLimit = srcSize - kLastLiterals;
    const size_t mfLimit = srcSize - kMfLimit;

    auto insertPos = [&](size_t p) {
        const uint32_t h = hash4(readU32LE(src + p));
        chain[p & kChainMask] = head[h];
        head[h] = static_cast<uint32_t>(p);
    };

    struct Match {
        size_t pos = 0;
        size_t len = 0;
    };

    auto findBestMatch = [&](size_t p, size_t minWanted) -> Match {
        Match best;
        if (p > mfLimit) return best;
        const uint32_t seq = readU32LE(src + p);
        const uint32_t h = hash4(seq);
        uint32_t cand = head[h];
        size_t bestLen = minWanted > kMinMatch ? (minWanted - 1u) : (kMinMatch - 1u);
        size_t probes = kMaxProbes;
        while (cand != 0xFFFFFFFFu && probes-- > 0) {
            if (cand >= p) break;
            const size_t dist = p - cand;
            if (dist > kMaxDistance) break;
            if (src[cand + bestLen] == src[p + bestLen] && readU32LE(src + cand) == seq) {
                size_t len = kMinMatch;
                while (p + len < matchLimit && src[p + len] == src[cand + len]) {
                    ++len;
                }
                if (len > bestLen) {
                    bestLen = len;
                    best.pos = cand;
                    best.len = len;
                    if (bestLen >= 256u || p + bestLen >= matchLimit) break;
                }
            }
            const uint32_t prev = chain[cand & kChainMask];
            if (prev >= cand) break;
            cand = prev;
        }
        return best;
    };

    size_t anchor = 0;
    size_t pos = 0;
    insertPos(0);
    ++pos;

    while (pos <= mfLimit) {
        Match m = findBestMatch(pos, kMinMatch);
        insertPos(pos);
        if (m.len < kMinMatch) {
            ++pos;
            continue;
        }

        // 1-byte lazy match check: if pos+1 yields a longer match, emit src[pos] as a literal.
        while (pos + 1u <= mfLimit) {
            Match m2 = findBestMatch(pos + 1u, m.len + 1u);
            if (m2.len >= m.len + 2u || (m2.len > m.len && pos > anchor)) {
                ++pos;
                insertPos(pos);
                m = m2;
            } else {
                break;
            }
        }

        size_t matchPos = m.pos;
        size_t matchLen = m.len;

        const size_t litLen = pos - anchor;
        const uint8_t tokenLit = static_cast<uint8_t>(std::min<size_t>(litLen, 15u));
        const uint8_t tokenMatch = static_cast<uint8_t>(std::min<size_t>(matchLen - kMinMatch, 15u));
        dst.push_back(static_cast<uint8_t>((tokenLit << 4) | tokenMatch));
        if (litLen >= 15u) writeLz4Length(dst, litLen - 15u);
        if (litLen > 0) dst.insert(dst.end(), src + anchor, src + pos);

        writeU16LE(dst, static_cast<uint16_t>(pos - matchPos));
        if (matchLen - kMinMatch >= 15u) writeLz4Length(dst, (matchLen - kMinMatch) - 15u);

        const size_t endMatch = pos + matchLen;
        const size_t insertEnd = std::min(endMatch, mfLimit + 1u);
        for (size_t q = pos + 1u; q < insertEnd; ++q) {
            insertPos(q);
        }
        pos = endMatch;
        anchor = pos;
    }

    // Final literals (no offset/match follows)
    const size_t lastLitLen = srcSize - anchor;
    dst.push_back(static_cast<uint8_t>(std::min<size_t>(lastLitLen, 15u) << 4));
    if (lastLitLen >= 15u) writeLz4Length(dst, lastLitLen - 15u);
    if (lastLitLen > 0) dst.insert(dst.end(), src + anchor, src + srcSize);
}

bool decompressLz4Block(const uint8_t* src, size_t srcLen, uint8_t* dst, size_t dstCap, size_t& outSize) {
    outSize = 0;
    if (dstCap == 0) return srcLen == 0;
    if (!src || !dst) return false;
    size_t sp = 0;
    size_t dp = 0;
    while (sp < srcLen) {
        const uint8_t token = src[sp++];
        size_t litLen = token >> 4;
        if (litLen == 15u) {
            uint8_t add = 0;
            do {
                if (sp >= srcLen) return false;
                add = src[sp++];
                litLen += add;
            } while (add == 255u);
        }
        if (sp + litLen > srcLen || dp + litLen > dstCap) return false;
        if (litLen > 0) {
            std::memcpy(dst + dp, src + sp, litLen);
            sp += litLen;
            dp += litLen;
        }
        if (sp == srcLen) break;
        if (sp + 2u > srcLen) return false;
        const size_t offset = size_t(src[sp]) | (size_t(src[sp + 1]) << 8);
        sp += 2u;
        if (offset == 0 || offset > dp) return false;
        size_t matchLen = (token & 0x0Fu) + 4u;
        if ((token & 0x0Fu) == 15u) {
            uint8_t add = 0;
            do {
                if (sp >= srcLen) return false;
                add = src[sp++];
                matchLen += add;
            } while (add == 255u);
        }
        if (dp + matchLen > dstCap) return false;
        for (size_t i = 0; i < matchLen; ++i) {
            dst[dp + i] = dst[dp - offset + i];
        }
        dp += matchLen;
    }
    outSize = dp;
    return true;
}

struct PlanEntry {
    bool tryCompress = true;
    std::string key;
    std::string srcPath;
    uint32_t nameOff = 0;
    uint32_t nameLen = 0;
    uint64_t dataOff = 0;
    uint32_t dataSize = 0;
    uint32_t flags = 0;
};

} // namespace

int main(int argc, char** argv) {
    if (argc != 2) {
        std::fprintf(stderr, "Usage: %s <plan_file>\n", argv[0]);
        return 1;
    }
    std::ifstream in(argv[1]);
    if (!in) {
        std::fprintf(stderr, "Failed to open plan: %s\n", argv[1]);
        return 1;
    }

    std::string outPathStr;
    std::string alignStr;
    if (!std::getline(in, outPathStr) || !std::getline(in, alignStr)) {
        std::fprintf(stderr, "Invalid plan header\n");
        return 1;
    }
    const uint64_t align = std::max<uint64_t>(4u, std::stoull(alignStr));

    std::vector<PlanEntry> entries;
    std::string line;
    while (std::getline(in, line)) {
        if (line.empty()) continue;
        const size_t t1 = line.find('\t');
        const size_t t2 = (t1 == std::string::npos) ? std::string::npos : line.find('\t', t1 + 1);
        if (t1 == std::string::npos || t2 == std::string::npos) {
            std::fprintf(stderr, "Malformed plan line: %s\n", line.c_str());
            return 1;
        }
        PlanEntry e;
        e.tryCompress = (line.substr(0, t1) != "0");
        e.key = line.substr(t1 + 1, t2 - t1 - 1);
        e.srcPath = line.substr(t2 + 1);
        entries.push_back(std::move(e));
    }

    std::vector<uint8_t> namesBlob;
    for (auto& e : entries) {
        e.nameOff = static_cast<uint32_t>(namesBlob.size());
        e.nameLen = static_cast<uint32_t>(e.key.size());
        namesBlob.insert(namesBlob.end(), e.key.begin(), e.key.end());
        namesBlob.push_back(0);
    }

    const uint64_t headerSize = 16ull + uint64_t(entries.size()) * 24ull + uint64_t(namesBlob.size());
    uint64_t curOff = (headerSize + align - 1ull) & ~(align - 1ull);

    fs::path outPath(outPathStr);
    fs::path tmpPath = outPath;
    tmpPath += ".tmp";
    fs::create_directories(outPath.parent_path());

    FILE* dst = std::fopen(tmpPath.c_str(), "wb");
    if (!dst) {
        std::fprintf(stderr, "Failed to open output: %s\n", tmpPath.c_str());
        return 1;
    }
    // Write placeholder header + directory + names, then seek back and patch offsets/sizes.
    std::vector<uint8_t> table(static_cast<size_t>(headerSize), 0u);
    std::fwrite(table.data(), 1, table.size(), dst);

    std::vector<uint8_t> rawBuf;
    std::vector<uint8_t> compBuf;
    std::vector<uint8_t> verifyBuf;
    uint64_t totalRaw = 0;
    uint64_t totalPacked = 0;
    size_t compressedCount = 0;

    for (auto& e : entries) {
        if (std::ftell(dst) != static_cast<long>(curOff)) {
            const uint64_t pos = static_cast<uint64_t>(std::ftell(dst));
            if (curOff > pos) {
                static const uint8_t zeros[64]{};
                uint64_t rem = curOff - pos;
                while (rem > 0) {
                    const size_t step = static_cast<size_t>(std::min<uint64_t>(rem, sizeof(zeros)));
                    std::fwrite(zeros, 1, step, dst);
                    rem -= step;
                }
            }
        }

        FILE* src = std::fopen(e.srcPath.c_str(), "rb");
        if (!src) {
            std::fprintf(stderr, "Missing input file: %s\n", e.srcPath.c_str());
            std::fclose(dst);
            return 1;
        }
        std::fseek(src, 0, SEEK_END);
        const long fsz = std::ftell(src);
        std::fseek(src, 0, SEEK_SET);
        if (fsz < 0) {
            std::fclose(src);
            std::fclose(dst);
            return 1;
        }
        rawBuf.resize(static_cast<size_t>(fsz));
        if (fsz > 0 && std::fread(rawBuf.data(), 1, rawBuf.size(), src) != rawBuf.size()) {
            std::fclose(src);
            std::fclose(dst);
            return 1;
        }
        std::fclose(src);

        e.dataOff = curOff;
        const size_t rawSize = rawBuf.size();
        totalRaw += rawSize;

        bool useComp = false;
        if (e.tryCompress && rawSize >= 32u && rawSize <= 128u * 1024u * 1024u) {
            compressLz4Block(rawBuf.data(), rawSize, compBuf);
            if (4u + compBuf.size() <= (rawSize * 96u) / 100u) {
                // Mandatory roundtrip verify before committing compressed payload
                verifyBuf.resize(rawSize);
                size_t decSz = 0;
                if (!decompressLz4Block(compBuf.data(), compBuf.size(), verifyBuf.data(), rawSize, decSz) ||
                    decSz != rawSize || std::memcmp(verifyBuf.data(), rawBuf.data(), rawSize) != 0) {
                    std::fprintf(stderr, "LZ4 roundtrip mismatch for %s\n", e.key.c_str());
                    std::fclose(dst);
                    return 1;
                }
                useComp = true;
            }
        }

        if (useComp) {
            std::vector<uint8_t> hdr4;
            writeU32BE(hdr4, static_cast<uint32_t>(rawSize));
            std::fwrite(hdr4.data(), 1, 4, dst);
            std::fwrite(compBuf.data(), 1, compBuf.size(), dst);
            e.dataSize = static_cast<uint32_t>(4u + compBuf.size());
            e.flags = 1u;
            ++compressedCount;
        } else {
            if (rawSize > 0) std::fwrite(rawBuf.data(), 1, rawSize, dst);
            e.dataSize = static_cast<uint32_t>(rawSize);
            e.flags = 0u;
        }
        totalPacked += e.dataSize;
        curOff = (curOff + e.dataSize + align - 1ull) & ~(align - 1ull);
        if (curOff > 0x7FFF0000ull) {
            std::fprintf(stderr, "Pack %s exceeds 2GiB fseek limit\n", outPathStr.c_str());
            std::fclose(dst);
            return 1;
        }
    }

    // Pad tail to aligned curOff
    const uint64_t endPos = static_cast<uint64_t>(std::ftell(dst));
    if (curOff > endPos) {
        static const uint8_t zeros[64]{};
        std::fwrite(zeros, 1, static_cast<size_t>(curOff - endPos), dst);
    }

    // Populate OBPK v2 header + directory + name table at offset 0
    std::vector<uint8_t> hdr;
    hdr.reserve(static_cast<size_t>(headerSize));
    hdr.insert(hdr.end(), {'O', 'B', 'P', 'K'});
    writeU32BE(hdr, 2u);
    writeU32BE(hdr, static_cast<uint32_t>(entries.size()));
    writeU32BE(hdr, static_cast<uint32_t>(namesBlob.size()));
    for (const auto& e : entries) {
        writeU32BE(hdr, e.nameOff);
        writeU32BE(hdr, e.nameLen);
        writeU64BE(hdr, e.dataOff);
        writeU32BE(hdr, e.dataSize);
        writeU32BE(hdr, e.flags);
    }
    hdr.insert(hdr.end(), namesBlob.begin(), namesBlob.end());
    std::fseek(dst, 0, SEEK_SET);
    std::fwrite(hdr.data(), 1, hdr.size(), dst);
    std::fflush(dst);
    std::fclose(dst);

    fs::rename(tmpPath, outPath);
    std::printf("[lz4_pack] %s: %zu entries (%zu LZ4), raw=%.2f MB -> packed=%.2f MB\n",
                outPath.filename().c_str(), entries.size(), compressedCount,
                totalRaw / 1048576.0, curOff / 1048576.0);
    return 0;
}
