// Verifies exact mathematical parity of GPU-accelerated optimizations:
//  1) 4-bone 3x4 row-packed GPU vertex skinning vs CPU content::deformSkinVertex()
//  2) CPU-precomputed uVignetteMat vs verbatim main player/vignette.gdshader
//  3) Fast orthonormal 3x3 normal-matrix check vs full mat4_affineInverse()
#include "content/skin_loader.h"
#include "math/math.h"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <random>
#include <vector>

namespace {

void require(bool cond, const char* msg) {
    if (!cond) {
        std::fprintf(stderr, "FAIL: %s\n", msg);
        std::exit(1);
    }
}

struct Vec4f {
    float x, y, z, w;
};

Vec4f mulMat4(const Mat4& m, const Vec4f& v) {
    return {
        m.m[0]*v.x + m.m[4]*v.y + m.m[8]*v.z  + m.m[12]*v.w,
        m.m[1]*v.x + m.m[5]*v.y + m.m[9]*v.z  + m.m[13]*v.w,
        m.m[2]*v.x + m.m[6]*v.y + m.m[10]*v.z + m.m[14]*v.w,
        m.m[3]*v.x + m.m[7]*v.y + m.m[11]*v.z + m.m[15]*v.w,
    };
}

Mat4 makeBrightnessMat(float b) {
    Mat4 m = Mat4::identity();
    m.m[12] = b; m.m[13] = b; m.m[14] = b;
    return m;
}
Mat4 makeContrastMat(float c) {
    const float t = (1.0f - c) * 0.5f;
    Mat4 m = Mat4::identity();
    m.m[0] = c; m.m[5] = c; m.m[10] = c;
    m.m[12] = t; m.m[13] = t; m.m[14] = t;
    return m;
}
Mat4 makeSaturationMat(float s, float rv, float gv, float bv) {
    const float oms = 1.0f - s;
    const float lx = 0.3086f * oms;
    const float ly = 0.6094f * oms;
    const float lz = 0.0820f * oms;
    Mat4 m = Mat4::identity();
    m.m[0] = lx + s * rv; m.m[1] = lx;          m.m[2]  = lx;
    m.m[4] = ly;          m.m[5] = ly + s * gv; m.m[6]  = ly;
    m.m[8] = lz;          m.m[9] = lz;          m.m[10] = lz + s * bv;
    return m;
}

float sourceCanvasQuant(float v) {
    return std::floor(std::clamp(v, 0.0f, 1.0f) * 255.0f + 0.5f) / 255.0f;
}

void testGpuSkinningParity() {
    std::mt19937 rng(20261121u);
    std::uniform_real_distribution<float> distPos(-5.0f, 5.0f);
    std::uniform_real_distribution<float> distAng(-3.1415926f, 3.1415926f);
    std::uniform_real_distribution<float> distScale(0.5f, 1.8f);
    std::uniform_int_distribution<int> distBone(0, 31);
    std::uniform_real_distribution<float> distW(0.0f, 1.0f);

    std::vector<Mat4> palette(32);
    std::array<Vec4f, 96> uBones{};
    for (size_t b = 0; b < 32; ++b) {
        const Mat4 t = mat4_translate({distPos(rng), distPos(rng), distPos(rng)});
        const Mat4 rx = mat4_rotate(distAng(rng), {1, 0, 0});
        const Mat4 ry = mat4_rotate(distAng(rng), {0, 1, 0});
        const Mat4 rz = mat4_rotate(distAng(rng), {0, 0, 1});
        const Mat4 sc = mat4_scale({distScale(rng), distScale(rng), distScale(rng)});
        palette[b] = mat4_multiply(t, mat4_multiply(mat4_multiply(ry, rx), mat4_multiply(rz, sc)));
        const float* m = palette[b].m;
        uBones[b * 3 + 0] = {m[0], m[4], m[8],  m[12]};
        uBones[b * 3 + 1] = {m[1], m[5], m[9],  m[13]};
        uBones[b * 3 + 2] = {m[2], m[6], m[10], m[14]};
    }

    float maxPosErr = 0.0f;
    float maxNormErr = 0.0f;
    for (int i = 0; i < 2000; ++i) {
        content::SkinVertex sv{};
        sv.position = {distPos(rng), distPos(rng), distPos(rng)};
        Vec3 n = {distPos(rng), distPos(rng), distPos(rng)};
        sv.normal = (n.length() > 1e-4f) ? n.normalize() : Vec3{0, 1, 0};

        float wsum = 0.0f;
        for (int k = 0; k < 4; ++k) {
            sv.bones[k] = static_cast<uint16_t>(distBone(rng));
            sv.weights[k] = (i % 5 == 0 && k > 0) ? 0.0f : distW(rng);
            wsum += sv.weights[k];
        }
        if (wsum <= 1e-6f) { sv.weights[0] = 1.0f; wsum = 1.0f; }
        for (int k = 0; k < 4; ++k) sv.weights[k] /= wsum;

        Vec3 cpuPos{}, cpuNorm{};
        require(content::deformSkinVertex(sv, 4, palette, cpuPos, cpuNorm), "deformSkinVertex failed");

        // Exact mirror of kRuntimeMeshSkinnedVertexShader
        const int j0 = sv.bones[0] * 3, j1 = sv.bones[1] * 3, j2 = sv.bones[2] * 3, j3 = sv.bones[3] * 3;
        auto blendRow = [&](int row) -> Vec4f {
            return {
                uBones[j0 + row].x * sv.weights[0] + uBones[j1 + row].x * sv.weights[1] + uBones[j2 + row].x * sv.weights[2] + uBones[j3 + row].x * sv.weights[3],
                uBones[j0 + row].y * sv.weights[0] + uBones[j1 + row].y * sv.weights[1] + uBones[j2 + row].y * sv.weights[2] + uBones[j3 + row].y * sv.weights[3],
                uBones[j0 + row].z * sv.weights[0] + uBones[j1 + row].z * sv.weights[1] + uBones[j2 + row].z * sv.weights[2] + uBones[j3 + row].z * sv.weights[3],
                uBones[j0 + row].w * sv.weights[0] + uBones[j1 + row].w * sv.weights[1] + uBones[j2 + row].w * sv.weights[2] + uBones[j3 + row].w * sv.weights[3],
            };
        };
        const Vec4f r0 = blendRow(0), r1 = blendRow(1), r2 = blendRow(2);
        const Vec3 gpuPos = {
            r0.x * sv.position.x + r0.y * sv.position.y + r0.z * sv.position.z + r0.w,
            r1.x * sv.position.x + r1.y * sv.position.y + r1.z * sv.position.z + r1.w,
            r2.x * sv.position.x + r2.y * sv.position.y + r2.z * sv.position.z + r2.w,
        };
        const Vec3 rawN = {
            r0.x * sv.normal.x + r0.y * sv.normal.y + r0.z * sv.normal.z,
            r1.x * sv.normal.x + r1.y * sv.normal.y + r1.z * sv.normal.z,
            r2.x * sv.normal.x + r2.y * sv.normal.y + r2.z * sv.normal.z,
        };
        const float l2 = rawN.x*rawN.x + rawN.y*rawN.y + rawN.z*rawN.z;
        const Vec3 gpuNorm = (l2 > 1e-12f) ? (rawN * (1.0f / std::sqrt(l2))) : Vec3{0, 1, 0};

        maxPosErr = std::max(maxPosErr, (cpuPos - gpuPos).length());
        maxNormErr = std::max(maxNormErr, (cpuNorm - gpuNorm).length());
    }
    require(maxPosErr < 1e-5f, "GPU skinning position error exceeded 1e-5");
    require(maxNormErr < 1e-5f, "GPU skinning normal error exceeded 1e-5");
    std::printf("[parity] GPU 4-bone skinning: maxPosErr=%.2e maxNormErr=%.2e PASS\n", maxPosErr, maxNormErr);
}

void testVignetteMatrixParity() {
    std::mt19937 rng(424242u);
    std::uniform_real_distribution<float> distCol(0.0f, 1.0f);
    std::uniform_real_distribution<float> distBr(-0.5f, 0.5f);
    std::uniform_real_distribution<float> distCon(0.2f, 2.5f);
    std::uniform_real_distribution<float> distSat(0.0f, 2.5f);

    float maxFloatErr = 0.0f;
    int quantDiffs = 0;
    for (int i = 0; i < 10000; ++i) {
        const float br = (i == 0) ? 0.15f : distBr(rng);
        const float co = (i == 0) ? 1.176f : distCon(rng);
        const float sa = (i == 0) ? 0.23f : distSat(rng);
        const float rv = (i < 5000) ? 1.0f : distCol(rng);
        const float gv = (i < 5000) ? 1.0f : distCol(rng);
        const float bv = (i < 5000) ? 1.0f : distCol(rng);
        const float tf = (i < 5000) ? 0.0f : distCol(rng);
        const Vec4f tint = {distCol(rng), distCol(rng), distCol(rng), 1.0f};
        const Vec4f c = {sourceCanvasQuant(distCol(rng)), sourceCanvasQuant(distCol(rng)), sourceCanvasQuant(distCol(rng)), 1.0f};
        const Vec4f mixed = {
            c.x + (c.x * tint.x - c.x) * tf,
            c.y + (c.y * tint.y - c.y) * tf,
            c.z + (c.z * tint.z - c.z) * tf,
            1.0f,
        };

        const Mat4 mB = makeBrightnessMat(br);
        const Mat4 mC = makeContrastMat(co);
        const Mat4 mS = makeSaturationMat(sa, rv, gv, bv);

        // Reference: sequential B * (C * (S * mixed))
        const Vec4f ref = mulMat4(mB, mulMat4(mC, mulMat4(mS, mixed)));
        // Hoisted CPU uniform matrix: (B * C * S) * mixed
        const Mat4 hoisted = mat4_multiply(mat4_multiply(mB, mC), mS);
        const Vec4f opt = mulMat4(hoisted, mixed);

        maxFloatErr = std::max({maxFloatErr, std::fabs(ref.x - opt.x), std::fabs(ref.y - opt.y), std::fabs(ref.z - opt.z)});
        if (sourceCanvasQuant(ref.x) != sourceCanvasQuant(opt.x) ||
            sourceCanvasQuant(ref.y) != sourceCanvasQuant(opt.y) ||
            sourceCanvasQuant(ref.z) != sourceCanvasQuant(opt.z)) {
            ++quantDiffs;
        }
    }
    require(maxFloatErr < 1e-5f, "Hoisted uVignetteMat float error exceeded 1e-5");
    require(quantDiffs == 0, "Hoisted uVignetteMat differed after 8-bit quantization");
    std::printf("[parity] CPU-hoisted uVignetteMat: maxFloatErr=%.2e quantDiffs=%d/10000 PASS\n", maxFloatErr, quantDiffs);
}

void testOrthonormalNormalMatrixParity() {
    std::mt19937 rng(98765u);
    std::uniform_real_distribution<float> distPos(-50.0f, 50.0f);
    std::uniform_real_distribution<float> distAng(-3.1415926f, 3.1415926f);
    float maxErr = 0.0f;
    for (int i = 0; i < 1000; ++i) {
        const Mat4 t = mat4_translate({distPos(rng), distPos(rng), distPos(rng)});
        const Mat4 r = mat4_multiply(mat4_rotate(distAng(rng), {0, 1, 0}),
                       mat4_multiply(mat4_rotate(distAng(rng), {1, 0, 0}),
                                     mat4_rotate(distAng(rng), {0, 0, 1})));
        const Mat4 model = mat4_multiply(t, r);
        const Mat4 inv = mat4_affineInverse(model);
        for (int col = 0; col < 3; ++col) {
            for (int row = 0; row < 3; ++row) {
                const float ref = inv.m[row * 4 + col]; // transpose(inv(model))
                const float fast = model.m[col * 4 + row];
                maxErr = std::max(maxErr, std::fabs(ref - fast));
            }
        }
    }
    require(maxErr < 1e-5f, "Orthonormal normal matrix fast path error exceeded 1e-5");
    std::printf("[parity] Orthonormal normal matrix fast path: maxErr=%.2e PASS\n", maxErr);
}

struct TestLight {
    Vec3 pos;
    float invR;
    Vec3 col;
    float attenuation;
    uint32_t mask;
};

static Vec3 evalACES(Vec3 c) {
    constexpr float exposure_bias = 1.8f;
    constexpr float A = 0.0245786f;
    constexpr float B = 0.000090537f;
    constexpr float C = 0.983729f;
    constexpr float D = 0.432951f;
    constexpr float E = 0.238081f;
    float r = (0.59719f * c.x + 0.35458f * c.y + 0.04823f * c.z) * exposure_bias;
    float g = (0.07600f * c.x + 0.90834f * c.y + 0.01566f * c.z) * exposure_bias;
    float b = (0.02840f * c.x + 0.13383f * c.y + 0.83777f * c.z) * exposure_bias;
    auto curve = [](float x) { return (x * (x + A) - B) / (x * (C * x + D) + E); };
    const float ct0 = curve(r), ct1 = curve(g), ct2 = curve(b);
    const float invWt = 1.0f / curve(exposure_bias);
    return {
        std::clamp((1.60475f * ct0 - 0.53108f * ct1 - 0.07367f * ct2) * invWt, 0.0f, 1.0f),
        std::clamp((-0.10208f * ct0 + 1.10813f * ct1 - 0.00605f * ct2) * invWt, 0.0f, 1.0f),
        std::clamp((-0.00327f * ct0 - 0.07276f * ct1 + 1.07602f * ct2) * invWt, 0.0f, 1.0f),
    };
}

static Vec3 evalLinToSrgb(Vec3 c) {
    auto ch = [](float x) {
        const float s1 = std::sqrt(std::max(x, 0.0f));
        const float s2 = std::sqrt(s1);
        const float s3 = std::sqrt(s2);
        return std::clamp(0.585122381f * s1 + 0.783140355f * s2 - 0.368262736f * s3, 0.0f, 1.0f);
    };
    return {ch(c.x), ch(c.y), ch(c.z)};
}

static Vec3 evalLitShaderVariant(int variant, Vec3 albedoRgb, Vec3 worldPos, Vec3 worldNorm,
                                 Vec3 ambient, float exposure, uint32_t objMask,
                                 const std::vector<TestLight>& lights, bool checkMask = true) {
    auto safeNorm = [](Vec3 v) {
        float l2 = v.x * v.x + v.y * v.y + v.z * v.z;
        float inv = 1.0f / std::sqrt(std::max(l2, 1e-12f));
        return Vec3{v.x * inv, v.y * inv, v.z * inv};
    };
    Vec3 N = safeNorm(worldNorm);
    Vec3 c0{std::max(albedoRgb.x, 0.0f), std::max(albedoRgb.y, 0.0f), std::max(albedoRgb.z, 0.0f)};
    auto srgbToLin = [](float x) { return x * (x * (x * 0.305306011f + 0.682171111f) + 0.012522878f); };
    Vec3 lin{srgbToLin(c0.x), srgbToLin(c0.y), srgbToLin(c0.z)};
    Vec3 diffuse = ambient;
    // variant:
    //  0 = reference branched 8-light
    //  1 = branchless Full (8-light, omni+dir, CPU prefiltered, invR2 + exp2/log2)
    //  2 = branchless LitPow4 (4-light, invR2 + exp2/log2, premul exposure)
    //  3 = branchless LitFast4 (4-light, decay in {1,2}, premul exposure)
    //  4 = branchless LitPow2 (2-light, invR2 + exp2/log2, premul exposure)
    //  5 = branchless LitFast2 (2-light, decay in {1,2}, premul exposure)
    //  6 = branchless LitPow8 (8-light omni, invR2 + exp2/log2, premul exposure)
    //  7 = branchless LitAtt1_4 (4-light att==1, single RCP, premul exposure)
    //  8 = branchless LitAtt1_2 (2-light att==1, single RCP, premul exposure)
    //  9 = branchless LitAtt1_1 (1-light att==1, single RCP, premul exposure)
    // 10 = branchless LitAtt1_5 (5-light att==1, single RCP, premul exposure)
    // 11 = branchless LitAtt1_8 (8-light att==1, single RCP, premul exposure)
    // 12 = branchless LitDir1   (1 directional light, premul exposure)
    // 13 = branchless Lit0      (0 lights, ambient only, premul exposure)
    const bool premulExp = (variant >= 2);
    if (premulExp) {
        diffuse = {diffuse.x * exposure, diffuse.y * exposure, diffuse.z * exposure};
    }
    if (variant == 0) {
        for (size_t i = 0; i < lights.size(); ++i) {
            const TestLight& L = lights[i];
            if (checkMask && (L.mask & objMask) == 0u) continue;
            if (L.invR < 0.0f) {
                float ndl = std::max(N.x * L.pos.x + N.y * L.pos.y + N.z * L.pos.z, 0.0f);
                diffuse = {diffuse.x + L.col.x * ndl, diffuse.y + L.col.y * ndl, diffuse.z + L.col.z * ndl};
                continue;
            }
            Vec3 toL{L.pos.x - worldPos.x, L.pos.y - worldPos.y, L.pos.z - worldPos.z};
            float distSq = toL.x * toL.x + toL.y * toL.y + toL.z * toL.z;
            float invR = L.invR;
            float x2 = distSq * (invR * invR);
            if (x2 >= 1.0f) continue;
            float ndot = N.x * toL.x + N.y * toL.y + N.z * toL.z;
            if (ndot <= 0.0f) continue;
            float invDist = 1.0f / std::sqrt(std::max(distSq, 1e-8f));
            float ndl = ndot * invDist;
            float w = 1.0f - x2 * x2;
            float decay = L.attenuation;
            float invDiv = (decay == 2.0f) ? (invDist * invDist)
                         : (decay == 1.0f) ? invDist
                         : std::pow(std::max(distSq * invDist, 0.0001f), -decay);
            float f = ndl * w * w * invDiv;
            diffuse = {diffuse.x + L.col.x * f, diffuse.y + L.col.y * f, diffuse.z + L.col.z * f};
        }
    } else if (variant == 13) {
        // Lit0: ambient only (already premultiplied by exposure).
    } else if (variant == 12) {
        if (!lights.empty()) {
            const TestLight& L = lights[0];
            float ndl = std::max(N.x * L.pos.x + N.y * L.pos.y + N.z * L.pos.z, 0.0f);
            diffuse = {diffuse.x + L.col.x * exposure * ndl,
                       diffuse.y + L.col.y * exposure * ndl,
                       diffuse.z + L.col.z * exposure * ndl};
        }
    } else {
        // CPU always pre-filters lights by cullMask before uploading LightBlock.
        std::vector<TestLight> filtered;
        for (const auto& L : lights) {
            if (!checkMask || (L.mask & objMask) != 0u) filtered.push_back(L);
        }
        const size_t slots = (variant == 1 || variant == 6 || variant == 11) ? 8u
                           : (variant == 10) ? 5u
                           : ((variant == 2 || variant == 3 || variant == 7) ? 4u
                           : ((variant == 9) ? 1u : 2u));
        for (size_t i = 0; i < slots; ++i) {
            TestLight L{};
            float invR2 = 0.0f;
            float negHalfAttPlus1 = -1.0f;
            if (i < filtered.size()) {
                L = filtered[i];
                invR2 = (L.invR < 0.0f) ? -1.0f : (L.invR * L.invR);
                negHalfAttPlus1 = -0.5f * (L.attenuation + 1.0f);
                if (premulExp) {
                    L.col = {L.col.x * exposure, L.col.y * exposure, L.col.z * exposure};
                }
            } else {
                L = {{0.0f, 0.0f, 0.0f}, 0.0f, {0.0f, 0.0f, 0.0f}, 1.0f, 0u};
            }
            float isOmni = (invR2 >= 0.0f) ? 1.0f : 0.0f;
            float dirTerm = std::max(N.x * L.pos.x + N.y * L.pos.y + N.z * L.pos.z, 0.0f);
            Vec3 toL{L.pos.x - worldPos.x, L.pos.y - worldPos.y, L.pos.z - worldPos.z};
            float distSq = toL.x * toL.x + toL.y * toL.y + toL.z * toL.z;
            float x2 = std::min(distSq * std::max(invR2, 0.0f), 1.0f);
            float w = 1.0f - x2 * x2;
            float ndot = std::max(N.x * toL.x + N.y * toL.y + N.z * toL.z, 0.0f);
            float falloff = 0.0f;
            if (variant == 7 || variant == 8 || variant == 9 || variant == 10 || variant == 11) {
                falloff = 1.0f / std::max(distSq, 1e-8f);
            } else if (variant == 3 || variant == 5) {
                float invDist = 1.0f / std::sqrt(std::max(distSq, 1e-8f));
                float invD2 = invDist * invDist;
                falloff = (negHalfAttPlus1 < -1.25f) ? (invD2 * invDist) : invD2;
            } else {
                falloff = std::exp2(std::log2(std::max(distSq, 1e-8f)) * negHalfAttPlus1);
            }
            float omniTerm = ndot * w * w * falloff;
            float term = (variant == 1) ? (dirTerm + (omniTerm - dirTerm) * isOmni) : omniTerm;
            diffuse = {diffuse.x + L.col.x * term, diffuse.y + L.col.y * term, diffuse.z + L.col.z * term};
        }
    }
    const float finalExp = premulExp ? 1.0f : exposure;
    Vec3 lit{diffuse.x * lin.x * finalExp, diffuse.y * lin.y * finalExp, diffuse.z * lin.z * finalExp};
    Vec3 out = evalLinToSrgb(evalACES(lit));
    require(std::isfinite(out.x) && std::isfinite(out.y) && std::isfinite(out.z), "Non-finite lit shader output");
    return out;
}

void testLitShaderVariantParity() {
    std::mt19937 rng(778899u);
    std::uniform_real_distribution<float> distCol(0.05f, 1.0f);
    std::uniform_real_distribution<float> distPos(-6.0f, 6.0f);
    std::uniform_real_distribution<float> distNorm(-1.0f, 1.0f);
    std::uniform_real_distribution<float> distRange(2.0f, 12.0f);

    float maxFullErr = 0.0f;
    float maxPow8Err = 0.0f;
    float maxPow4Err = 0.0f;
    float maxFast4Err = 0.0f;
    float maxPow2Err = 0.0f;
    float maxFast2Err = 0.0f;
    float maxAtt14Err = 0.0f;
    float maxAtt12Err = 0.0f;
    float maxAtt11Err = 0.0f;
    float maxAtt15Err = 0.0f;
    float maxAtt18Err = 0.0f;
    float maxDir1Err = 0.0f;
    float maxLit0Err = 0.0f;
    auto err3 = [](Vec3 a, Vec3 b) {
        return std::max({std::fabs(a.x - b.x), std::fabs(a.y - b.y), std::fabs(a.z - b.z)});
    };

    for (int sample = 0; sample < 2000; ++sample) {
        Vec3 wp = (sample == 0) ? Vec3{0.0f, 0.0f, 0.0f} : Vec3{distPos(rng), distPos(rng), distPos(rng)};
        Vec3 wn = (sample == 1) ? Vec3{0.0f, 0.0f, 0.0f} : Vec3{distNorm(rng), distNorm(rng), distNorm(rng)};
        if (sample > 1 && wn.x * wn.x + wn.y * wn.y + wn.z * wn.z < 1e-4f) wn = {0.0f, 1.0f, 0.0f};
        Vec3 alb{distCol(rng), distCol(rng), distCol(rng)};
        Vec3 amb{0.02f, 0.02f, 0.02f};
        float exp = (sample % 2 == 0) ? 1.0f : 2.3f;
        uint32_t objMask = (sample % 3 == 0) ? 0x1u : 0xFFFFFFFFu;

        // 1) Full 8-light (including directional light, mask mismatch, out-of-range, unused slots)
        const size_t nFull = static_cast<size_t>((sample % 8) + 1);
        std::vector<TestLight> fullLights(nFull), pow8Lights(nFull);
        for (size_t i = 0; i < nFull; ++i) {
            Vec3 lp = (i == 0 && sample == 0) ? wp : Vec3{distPos(rng), distPos(rng), distPos(rng)};
            float invR = (i == 0 && sample % 4 == 0) ? -1.0f : (1.0f / distRange(rng));
            Vec3 dirLp = lp;
            if (invR < 0.0f) {
                float len = std::sqrt(dirLp.x * dirLp.x + dirLp.y * dirLp.y + dirLp.z * dirLp.z);
                if (len > 1e-4f) dirLp = {dirLp.x / len, dirLp.y / len, dirLp.z / len};
                else dirLp = {0.0f, 1.0f, 0.0f};
            }
            Vec3 lc{distCol(rng) * 3.0f, distCol(rng) * 3.0f, distCol(rng) * 3.0f};
            float att = (i % 3 == 0) ? 1.46409f : ((i % 3 == 1) ? 1.0f : 2.0f);
            uint32_t m = (i % 2 == 0) ? 0xFFFFFFFFu : 0x2u;
            fullLights[i] = {dirLp, invR, lc, att, m};
            pow8Lights[i] = {lp, 1.0f / distRange(rng), lc, att, 0xFFFFFFFFu};
        }
        maxFullErr = std::max(maxFullErr, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, objMask, fullLights, true),
            evalLitShaderVariant(1, alb, wp, wn, amb, exp, objMask, fullLights, true)));
        maxPow8Err = std::max(maxPow8Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, pow8Lights, false),
            evalLitShaderVariant(6, alb, wp, wn, amb, exp, 0xFFFFFFFFu, pow8Lights, false)));

        // 2) 4-light and 2-light variants (including partially-filled count < slots)
        const size_t n4 = static_cast<size_t>((sample % 4) + 1);
        const size_t n2 = static_cast<size_t>((sample % 2) + 1);
        std::vector<TestLight> fastLights(n4), powLights(n4), att1Lights(n4);
        for (size_t i = 0; i < n4; ++i) {
            Vec3 lp{distPos(rng), distPos(rng), distPos(rng)};
            float invR = 1.0f / distRange(rng);
            Vec3 lc{distCol(rng) * 3.0f, distCol(rng) * 3.0f, distCol(rng) * 3.0f};
            fastLights[i] = {lp, invR, lc, (i % 2 == 0) ? 1.0f : 2.0f, 0xFFFFFFFFu};
            powLights[i] = {lp, invR, lc, (i == 0) ? 1.46409f : ((i == 1) ? 1.0f : 2.0f), 0xFFFFFFFFu};
            att1Lights[i] = {lp, invR, lc, 1.0f, 0xFFFFFFFFu};
        }
        maxPow4Err = std::max(maxPow4Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, powLights, false),
            evalLitShaderVariant(2, alb, wp, wn, amb, exp, 0xFFFFFFFFu, powLights, false)));
        maxFast4Err = std::max(maxFast4Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, fastLights, false),
            evalLitShaderVariant(3, alb, wp, wn, amb, exp, 0xFFFFFFFFu, fastLights, false)));
        maxAtt14Err = std::max(maxAtt14Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att1Lights, false),
            evalLitShaderVariant(7, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att1Lights, false)));

        std::vector<TestLight> fast2(fastLights.begin(), fastLights.begin() + std::min(n2, n4));
        std::vector<TestLight> pow2(powLights.begin(), powLights.begin() + std::min(n2, n4));
        std::vector<TestLight> att12(att1Lights.begin(), att1Lights.begin() + std::min(n2, n4));
        maxPow2Err = std::max(maxPow2Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, pow2, false),
            evalLitShaderVariant(4, alb, wp, wn, amb, exp, 0xFFFFFFFFu, pow2, false)));
        maxFast2Err = std::max(maxFast2Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, fast2, false),
            evalLitShaderVariant(5, alb, wp, wn, amb, exp, 0xFFFFFFFFu, fast2, false)));
        maxAtt12Err = std::max(maxAtt12Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att12, false),
            evalLitShaderVariant(8, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att12, false)));

        // 3) Att1_1, Att1_5, Att1_8, Dir1, Lit0
        std::vector<TestLight> att11(att1Lights.begin(), att1Lights.begin() + 1);
        maxAtt11Err = std::max(maxAtt11Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att11, false),
            evalLitShaderVariant(9, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att11, false)));

        std::vector<TestLight> att18(nFull);
        for (size_t i = 0; i < nFull; ++i) {
            att18[i] = {pow8Lights[i].pos, pow8Lights[i].invR, pow8Lights[i].col, 1.0f, 0xFFFFFFFFu};
        }
        maxAtt18Err = std::max(maxAtt18Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att18, false),
            evalLitShaderVariant(11, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att18, false)));

        const size_t n5 = std::min<size_t>(nFull, 5u);
        std::vector<TestLight> att15(att18.begin(), att18.begin() + n5);
        maxAtt15Err = std::max(maxAtt15Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att15, false),
            evalLitShaderVariant(10, alb, wp, wn, amb, exp, 0xFFFFFFFFu, att15, false)));

        Vec3 sunDir{distNorm(rng), distNorm(rng), distNorm(rng)};
        float slen = std::sqrt(sunDir.x*sunDir.x + sunDir.y*sunDir.y + sunDir.z*sunDir.z);
        sunDir = (slen > 1e-4f) ? Vec3{sunDir.x/slen, sunDir.y/slen, sunDir.z/slen} : Vec3{0.0f, 1.0f, 0.0f};
        std::vector<TestLight> dir1{{sunDir, -1.0f, {distCol(rng)*2.5f, distCol(rng)*2.5f, distCol(rng)*2.5f}, 1.0f, 0xFFFFFFFFu}};
        maxDir1Err = std::max(maxDir1Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, dir1, false),
            evalLitShaderVariant(12, alb, wp, wn, amb, exp, 0xFFFFFFFFu, dir1, false)));

        std::vector<TestLight> noLights;
        maxLit0Err = std::max(maxLit0Err, err3(
            evalLitShaderVariant(0, alb, wp, wn, amb, exp, 0xFFFFFFFFu, noLights, false),
            evalLitShaderVariant(13, alb, wp, wn, amb, exp, 0xFFFFFFFFu, noLights, false)));
    }
    require(maxFullErr <= 1e-5f, "Branchless Full shader equation error exceeded 1e-5");
    require(maxPow8Err <= 1e-5f, "Branchless LitPow8 shader equation error exceeded 1e-5");
    require(maxPow4Err <= 1e-5f, "Branchless LitPow4 shader equation error exceeded 1e-5");
    require(maxFast4Err <= 1e-5f, "Branchless LitFast4 shader equation error exceeded 1e-5");
    require(maxPow2Err <= 1e-5f, "Branchless LitPow2 shader equation error exceeded 1e-5");
    require(maxFast2Err <= 1e-5f, "Branchless LitFast2 shader equation error exceeded 1e-5");
    require(maxAtt14Err <= 1e-5f, "Branchless LitAtt1_4 shader equation error exceeded 1e-5");
    require(maxAtt12Err <= 1e-5f, "Branchless LitAtt1_2 shader equation error exceeded 1e-5");
    require(maxAtt11Err <= 1e-5f, "Branchless LitAtt1_1 shader equation error exceeded 1e-5");
    require(maxAtt15Err <= 1e-5f, "Branchless LitAtt1_5 shader equation error exceeded 1e-5");
    require(maxAtt18Err <= 1e-5f, "Branchless LitAtt1_8 shader equation error exceeded 1e-5");
    require(maxDir1Err <= 1e-5f, "Branchless LitDir1 shader equation error exceeded 1e-5");
    require(maxLit0Err <= 1e-5f, "Branchless Lit0 shader equation error exceeded 1e-5");
    std::printf("[parity] Branchless Full/Pow8/Pow4/Fast4/Pow2/Fast2/Att1_{8,5,4,2,1}/Dir1/Lit0: full=%.2e pow8=%.2e att15=%.2e att11=%.2e dir1=%.2e lit0=%.2e PASS\n",
                maxFullErr, maxPow8Err, maxAtt15Err, maxAtt11Err, maxDir1Err, maxLit0Err);
}

void testBranchlessPostParity() {
    std::mt19937 rng(112233u);
    std::uniform_real_distribution<float> distCol(0.0f, 1.0f);
    const Mat4 vigMat = mat4_multiply(mat4_multiply(makeBrightnessMat(0.15f), makeContrastMat(1.176f)),
                                      makeSaturationMat(0.23f, 1.0f, 1.0f, 1.0f));
    const float postN = 7.0f;
    const float postInv = 1.0f / postN;
    float maxErr = 0.0f;
    int quantDiffs = 0;
    for (int mode = 0; mode < 12; ++mode) {
        const float envW = static_cast<float>(mode % 3);       // 0, 1, 2
        const float vigW = static_cast<float>((mode / 3) % 2); // 0, 1
        const float posW = static_cast<float>((mode / 6) % 2); // 0, 1
        for (int i = 0; i < 500; ++i) {
            Vec3 c{distCol(rng), distCol(rng), distCol(rng)};
            auto qbuf = [](Vec3 v) -> Vec3 { return {sourceCanvasQuant(v.x), sourceCanvasQuant(v.y), sourceCanvasQuant(v.z)}; };
            // Reference branched chain
            Vec3 ref = c;
            if (envW > 0.5f) {
                ref = {ref.x * 1.49f, ref.y * 1.49f, ref.z * 1.49f};
                if (envW > 1.5f) {
                    ref = {0.5f + (ref.x - 0.5f) * 0.8f, 0.5f + (ref.y - 0.5f) * 0.8f, 0.5f + (ref.z - 0.5f) * 0.8f};
                    float avg = (ref.x + ref.y + ref.z) * 0.33333f;
                    ref = {avg + (ref.x - avg) * 0.26f, avg + (ref.y - avg) * 0.26f, avg + (ref.z - avg) * 0.26f};
                }
            }
            ref = qbuf(ref);
            if (vigW > 0.5f) {
                Vec4f v = mulMat4(vigMat, {ref.x, ref.y, ref.z, 1.0f});
                ref = qbuf({v.x, v.y, v.z});
            }
            if (posW > 0.5f) {
                ref = {std::floor(ref.x * postN) / postN, std::floor(ref.y * postN) / postN, std::floor(ref.z * postN) / postN};
            }
            // Branchless chain with uPosterizeInv
            auto mix3 = [](Vec3 a, Vec3 b, float t) -> Vec3 {
                return {a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t, a.z + (b.z - a.z) * t};
            };
            Vec3 opt = c;
            float envOn = (envW >= 0.5f) ? 1.0f : 0.0f;
            float envFull = (envW >= 1.5f) ? 1.0f : 0.0f;
            Vec3 cEnv{opt.x * 1.49f, opt.y * 1.49f, opt.z * 1.49f};
            Vec3 cFull = mix3({0.5f, 0.5f, 0.5f}, cEnv, 0.8f);
            float avg = (cFull.x + cFull.y + cFull.z) * 0.33333f;
            cFull = mix3({avg, avg, avg}, cFull, 0.26f);
            opt = mix3(opt, mix3(cEnv, cFull, envFull), envOn);
            opt = {std::floor(std::clamp(opt.x, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f),
                   std::floor(std::clamp(opt.y, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f),
                   std::floor(std::clamp(opt.z, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f)};
            Vec4f vv = mulMat4(vigMat, {opt.x, opt.y, opt.z, 1.0f});
            Vec3 vig = {std::floor(std::clamp(vv.x, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f),
                        std::floor(std::clamp(vv.y, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f),
                        std::floor(std::clamp(vv.z, 0.0f, 1.0f) * 255.0f + 0.5f) * (1.0f / 255.0f)};
            opt = mix3(opt, vig, (vigW >= 0.5f) ? 1.0f : 0.0f);
            Vec3 pos{std::floor(opt.x * postN) * postInv, std::floor(opt.y * postN) * postInv, std::floor(opt.z * postN) * postInv};
            opt = mix3(opt, pos, (posW >= 0.5f) ? 1.0f : 0.0f);

            maxErr = std::max({maxErr, std::fabs(ref.x - opt.x), std::fabs(ref.y - opt.y), std::fabs(ref.z - opt.z)});
            if (sourceCanvasQuant(ref.x) != sourceCanvasQuant(opt.x) ||
                sourceCanvasQuant(ref.y) != sourceCanvasQuant(opt.y) ||
                sourceCanvasQuant(ref.z) != sourceCanvasQuant(opt.z)) {
                ++quantDiffs;
            }
        }
    }
    require(maxErr <= 1e-6f, "Branchless post-process float error exceeded 1e-6");
    require(quantDiffs == 0, "Branchless post-process differed after 8-bit quantization");
    std::printf("[parity] Branchless post-process + uPosterizeInv: maxErr=%.2e quantDiffs=%d/6000 PASS\n", maxErr, quantDiffs);
}

} // namespace

int main() {
    testGpuSkinningParity();
    testVignetteMatrixParity();
    testOrthonormalNormalMatrixParity();
    testLitShaderVariantParity();
    testBranchlessPostParity();
    std::printf("PASS: all GPU/CPU math parity tests\n");
    return 0;
}
