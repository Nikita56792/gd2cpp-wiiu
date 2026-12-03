// Host regression test for PCM16 + Microsoft 4-bit IMA-ADPCM WAV decoding,
// sample-accurate mid-block seeking, and streaming half-buffer parity.
#include "audio/wav_decoder.h"

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

namespace fs = std::filesystem;

namespace {

void writeLE16(std::vector<uint8_t>& out, uint16_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
}

void writeLE32(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xFFu));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xFFu));
}

void writePcm16Wav(const fs::path& path, uint32_t sampleRate, uint16_t channels,
                   const std::vector<int16_t>& L, const std::vector<int16_t>& R) {
    const uint32_t frames = static_cast<uint32_t>(L.size());
    const uint32_t dataSize = frames * channels * 2u;
    std::vector<uint8_t> buf;
    buf.reserve(44u + dataSize);
    buf.insert(buf.end(), {'R', 'I', 'F', 'F'});
    writeLE32(buf, 36u + dataSize);
    buf.insert(buf.end(), {'W', 'A', 'V', 'E'});
    buf.insert(buf.end(), {'f', 'm', 't', ' '});
    writeLE32(buf, 16u);
    writeLE16(buf, 1u);
    writeLE16(buf, channels);
    writeLE32(buf, sampleRate);
    writeLE32(buf, sampleRate * channels * 2u);
    writeLE16(buf, static_cast<uint16_t>(channels * 2u));
    writeLE16(buf, 16u);
    buf.insert(buf.end(), {'d', 'a', 't', 'a'});
    writeLE32(buf, dataSize);
    for (uint32_t i = 0; i < frames; ++i) {
        writeLE16(buf, static_cast<uint16_t>(L[i]));
        if (channels == 2) {
            writeLE16(buf, static_cast<uint16_t>(R[i]));
        }
    }
    FILE* f = std::fopen(path.c_str(), "wb");
    if (!f || std::fwrite(buf.data(), 1, buf.size(), f) != buf.size()) {
        std::fprintf(stderr, "Failed writing %s\n", path.c_str());
        std::exit(1);
    }
    std::fclose(f);
}

double computeSnrDb(const std::vector<int16_t>& ref, const std::vector<int16_t>& test) {
    double sig = 0.0;
    double err = 0.0;
    for (size_t i = 0; i < ref.size(); ++i) {
        const double s = static_cast<double>(ref[i]);
        const double d = s - static_cast<double>(test[i]);
        sig += s * s;
        err += d * d;
    }
    if (err <= 1e-12) return 120.0;
    return 10.0 * std::log10(sig / err);
}

void verifyCase(const fs::path& dir, const std::string& tag,
                uint32_t sampleRate, uint16_t channels, uint32_t frames) {
    std::vector<int16_t> refL(frames), refR(frames);
    constexpr double kTwoPi = 6.28318530717958647692;
    for (uint32_t i = 0; i < frames; ++i) {
        const double t = static_cast<double>(i) / static_cast<double>(sampleRate);
        const double env = 0.75 * (0.6 + 0.4 * std::sin(kTwoPi * 1.7 * t));
        refL[i] = static_cast<int16_t>(std::lround(env * 22000.0 * std::sin(kTwoPi * 440.0 * t)));
        refR[i] = static_cast<int16_t>(std::lround(env * 22000.0 * std::sin(kTwoPi * 660.0 * t + 0.7)));
    }

    const fs::path pcmPath = dir / (tag + "_pcm.wav");
    const fs::path imaPath = dir / (tag + "_ima.wav");
    writePcm16Wav(pcmPath, sampleRate, channels, refL, refR);

    // 1. Verify PCM16 decode is bit-exact.
    {
        FILE* fp = std::fopen(pcmPath.c_str(), "rb");
        openbr_wav::WavInfo info;
        if (!fp || !openbr_wav::parseWavHeader(fp, info)) {
            std::fprintf(stderr, "[%s] parseWavHeader failed on PCM16\n", tag.c_str());
            std::exit(1);
        }
        if (info.audioFormat != openbr_wav::kWavFormatPCM || info.channels != channels ||
            info.sampleRate != sampleRate || info.totalSamples != frames) {
            std::fprintf(stderr, "[%s] PCM16 header mismatch\n", tag.c_str());
            std::exit(1);
        }
        std::vector<int16_t> decL(frames), decR(frames);
        std::vector<uint8_t> scratch(8192);
        openbr_wav::decodeWavFramesAt(fp, info, 0, frames, decL.data(), decR.data(),
                                      scratch.data(), scratch.size(), nullptr);
        std::fclose(fp);
        if (decL != refL || (channels == 2 && decR != refR)) {
            std::fprintf(stderr, "[%s] PCM16 decode mismatch\n", tag.c_str());
            std::exit(1);
        }
    }

    // 2. Encode to Microsoft 4-bit IMA-ADPCM via ffmpeg and decode back via ffmpeg as bit-exact reference.
    const fs::path refDecPath = dir / (tag + "_ima_refdec.wav");
    const std::string cmd = "ffmpeg -y -v error -i \"" + pcmPath.string()
                          + "\" -c:a adpcm_ima_wav \"" + imaPath.string() + "\""
                          + " && ffmpeg -y -v error -i \"" + imaPath.string()
                          + "\" -c:a pcm_s16le \"" + refDecPath.string() + "\"";
    if (std::system(cmd.c_str()) != 0) {
        std::fprintf(stderr, "[%s] ffmpeg adpcm_ima_wav encode/decode failed\n", tag.c_str());
        std::exit(1);
    }

    // Load ffmpeg's reference PCM16 decode of the IMA-ADPCM stream (ffmpeg pads the final block to blockAlign).
    std::vector<int16_t> ffL(frames), ffR(frames);
    {
        FILE* fref = std::fopen(refDecPath.c_str(), "rb");
        openbr_wav::WavInfo rinfo;
        if (!fref || !openbr_wav::parseWavHeader(fref, rinfo) || rinfo.totalSamples < frames) {
            std::fprintf(stderr, "[%s] failed reading ffmpeg reference decode (got %u expected >= %u)\n",
                         tag.c_str(), rinfo.totalSamples, frames);
            std::exit(1);
        }
        std::vector<uint8_t> rscratch(8192);
        openbr_wav::decodeWavFramesAt(fref, rinfo, 0, frames, ffL.data(), ffR.data(),
                                      rscratch.data(), rscratch.size(), nullptr);
        std::fclose(fref);
    }

    // 3. Parse and full-decode IMA-ADPCM.
    FILE* fp = std::fopen(imaPath.c_str(), "rb");
    openbr_wav::WavInfo info;
    if (!fp || !openbr_wav::parseWavHeader(fp, info)) {
        std::fprintf(stderr, "[%s] parseWavHeader failed on IMA-ADPCM\n", tag.c_str());
        std::exit(1);
    }
    if (info.audioFormat != openbr_wav::kWavFormatImaAdpcm || info.channels != channels ||
        info.sampleRate != sampleRate || info.totalSamples != frames) {
        std::fprintf(stderr, "[%s] IMA header mismatch: fmt=%u ch=%u sr=%u total=%u (expected %u)\n",
                     tag.c_str(), info.audioFormat, info.channels, info.sampleRate,
                     info.totalSamples, frames);
        std::exit(1);
    }

    std::vector<int16_t> fullL(frames), fullR(frames);
    std::vector<uint8_t> scratch(8192);
    openbr_wav::decodeWavFramesAt(fp, info, 0, frames, fullL.data(), fullR.data(),
                                  scratch.data(), scratch.size(), nullptr);

    if (fullL != ffL || (channels == 2 && fullR != ffR)) {
        for (uint32_t i = 0; i < frames; ++i) {
            if (fullL[i] != ffL[i] || (channels == 2 && fullR[i] != ffR[i])) {
                std::fprintf(stderr, "[%s] Bit-exact mismatch vs ffmpeg at frame %u: L=%d/%d R=%d/%d\n",
                             tag.c_str(), i, fullL[i], ffL[i], fullR[i], ffR[i]);
                break;
            }
        }
        std::exit(1);
    }

    const double snrL = computeSnrDb(refL, fullL);
    const double snrR = (channels == 2) ? computeSnrDb(refR, fullR) : snrL;
    if (frames >= 4096u && (snrL < 34.0 || snrR < 34.0)) {
        std::fprintf(stderr, "[%s] IMA SNR too low: L=%.2f dB R=%.2f dB\n", tag.c_str(), snrL, snrR);
        std::exit(1);
    }

    // 4. Streaming decode in irregular chunks (matching 16384-frame streaming halves + mid-block seeks)
    // must match full decode bit-for-bit!
    std::vector<int16_t> streamL(frames), streamR(frames);
    openbr_wav::WavDecodeCache cache;
    uint32_t pos = 0;
    const uint32_t chunks[] = {173u, 16384u, 777u, 16384u, 4096u, 513u};
    size_t ci = 0;
    while (pos < frames) {
        const uint32_t n = std::min(frames - pos, chunks[ci++ % (sizeof(chunks) / sizeof(chunks[0]))]);
        openbr_wav::decodeWavFramesAt(fp, info, pos, n, streamL.data() + pos, streamR.data() + pos,
                                      scratch.data(), scratch.size(), &cache);
        pos += n;
    }
    if (streamL != fullL || (channels == 2 && streamR != fullR)) {
        std::fprintf(stderr, "[%s] Streaming IMA decode diverged from full decode\n", tag.c_str());
        std::exit(1);
    }

    // 5. Random mid-block seek + backward loop-wrap parity.
    const uint32_t seekStarts[] = {
        0u, 1u,
        info.samplesPerBlock > 3u ? info.samplesPerBlock - 3u : 0u,
        info.samplesPerBlock + 5u,
        frames > 300u ? frames - 300u : 0u,
        500u
    };
    for (uint32_t start : seekStarts) {
        if (start >= frames) continue;
        const uint32_t count = std::min<uint32_t>(750u, frames - start);
        std::vector<int16_t> subL(count), subR(count);
        openbr_wav::decodeWavFramesAt(fp, info, start, count, subL.data(), subR.data(),
                                      scratch.data(), scratch.size(), &cache);
        for (uint32_t i = 0; i < count; ++i) {
            if (subL[i] != fullL[start + i] || (channels == 2 && subR[i] != fullR[start + i])) {
                std::fprintf(stderr, "[%s] Seek mismatch at start=%u offset=%u\n", tag.c_str(), start, i);
                std::exit(1);
            }
        }
    }

    std::fclose(fp);
    const auto pcmSz = fs::file_size(pcmPath);
    const auto imaSz = fs::file_size(imaPath);
    std::printf("PASS [%s]: %ux%uHz -> PCM=%llu B, IMA=%llu B (%.2fx), SNR=%.1f/%.1f dB\n",
                tag.c_str(), channels, sampleRate,
                static_cast<unsigned long long>(pcmSz),
                static_cast<unsigned long long>(imaSz),
                static_cast<double>(pcmSz) / static_cast<double>(imaSz),
                snrL, snrR);
}

} // namespace

int main(int argc, char** argv) {
    const fs::path workDir = (argc >= 2) ? fs::path(argv[1]) : (fs::temp_directory_path() / "openbr_wav_adpcm_test");
    fs::create_directories(workDir);
    verifyCase(workDir, "mono_22k", 22050u, 1u, 37123u);
    verifyCase(workDir, "stereo_44k", 44100u, 2u, 49157u);
    verifyCase(workDir, "short_mono", 44100u, 1u, 317u);
    return 0;
}
