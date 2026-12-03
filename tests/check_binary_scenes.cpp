// Host ASan/UBSan test verifying 100% field-for-field parity between text
// .layout/.autoplay and binary .blayout/.bautoplay across all scenes, plus
// OBPK AssetPack round-trip integrity.
#include "content/asset_pack.h"
#include "content/autoplay_loader.h"
#include "content/layout_loader.h"

#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>

namespace fs = std::filesystem;
using namespace content;

namespace {

bool eqF(float a, float b) { return std::memcmp(&a, &b, sizeof(float)) == 0; }
bool eqD(double a, double b) { return std::memcmp(&a, &b, sizeof(double)) == 0; }
bool eqV2(const Vec2& a, const Vec2& b) { return eqF(a.x, b.x) && eqF(a.y, b.y); }
bool eqV3(const Vec3& a, const Vec3& b) { return eqF(a.x, b.x) && eqF(a.y, b.y) && eqF(a.z, b.z); }
bool eqV4(const Vec4& a, const Vec4& b) { return eqF(a.x, b.x) && eqF(a.y, b.y) && eqF(a.z, b.z) && eqF(a.w, b.w); }

template<size_t N>
bool eqArr(const std::array<float, N>& a, const std::array<float, N>& b) {
    for (size_t i = 0; i < N; ++i) if (!eqF(a[i], b[i])) return false;
    return true;
}

bool eqVecF(const std::vector<float>& a, const std::vector<float>& b) {
    if (a.size() != b.size()) return false;
    for (size_t i = 0; i < a.size(); ++i) if (!eqF(a[i], b[i])) return false;
    return true;
}

bool eqSceneVal(const SceneValue& a, const SceneValue& b) {
    if (a.index() != b.index()) return false;
    switch (a.index()) {
        case 0: return std::get<bool>(a) == std::get<bool>(b);
        case 1: return std::get<int>(a) == std::get<int>(b);
        case 2: return eqF(std::get<float>(a), std::get<float>(b));
        case 3: return std::get<std::string>(a) == std::get<std::string>(b);
        case 4: return eqV2(std::get<Vec2>(a), std::get<Vec2>(b));
        case 5: return eqV3(std::get<Vec3>(a), std::get<Vec3>(b));
        case 6: return std::get<int64_t>(a) == std::get<int64_t>(b);
        case 7: return eqD(std::get<double>(a), std::get<double>(b));
        default: return false;
    }
}

bool eqBinding(const LayoutManagerBinding& a, const LayoutManagerBinding& b) {
    return a.field == b.field && a.kind == b.kind && a.stringValues == b.stringValues &&
           eqVecF(a.floatValues, b.floatValues) && a.intValues == b.intValues &&
           eqV3(a.vec3Value, b.vec3Value) && eqF(a.floatValue, b.floatValue) &&
           a.intValue == b.intValue && a.boolValue == b.boolValue;
}

void assertLayoutsEqual(const SceneLayout& a, const SceneLayout& b) {
    assert(a.prefabName == b.prefabName);
    assert(a.camera.hasTransform == b.camera.hasTransform);
    assert(eqArr(a.camera.transform, b.camera.transform));
    assert(eqF(a.camera.fovDegrees, b.camera.fovDegrees));
    assert(eqF(a.camera.nearClip, b.camera.nearClip));
    assert(eqF(a.camera.farClip, b.camera.farClip));
    assert(a.camera.cullMask == b.camera.cullMask);
    assert(eqF(a.camera.lerpDuration, b.camera.lerpDuration));
    assert(a.camera.panSoundEnabled == b.camera.panSoundEnabled);

    assert(eqF(a.shakers.cameraIntensity, b.shakers.cameraIntensity));
    assert(eqF(a.shakers.cameraDuration, b.shakers.cameraDuration));
    assert(eqF(a.shakers.textDelay, b.shakers.textDelay));
    assert(eqF(a.shakers.textOffset1, b.shakers.textOffset1));
    assert(eqF(a.shakers.textOffset2, b.shakers.textOffset2));
    assert(eqF(a.shakers.shotgunDelay, b.shakers.shotgunDelay));
    assert(eqF(a.shakers.shotgunOffset1, b.shakers.shotgunOffset1));
    assert(eqF(a.shakers.shotgunOffset2, b.shakers.shotgunOffset2));

    assert(a.cameraSockets.size() == b.cameraSockets.size());
    for (size_t i = 0; i < a.cameraSockets.size(); ++i) {
        assert(a.cameraSockets[i].socketName == b.cameraSockets[i].socketName);
        assert(eqV3(a.cameraSockets[i].pos, b.cameraSockets[i].pos));
        assert(eqV3(a.cameraSockets[i].rotDegrees, b.cameraSockets[i].rotDegrees));
        assert(eqF(a.cameraSockets[i].fovDegrees, b.cameraSockets[i].fovDegrees));
    }

    assert(a.particles.size() == b.particles.size());
    for (size_t i = 0; i < a.particles.size(); ++i) {
        assert(a.particles[i].path == b.particles[i].path && a.particles[i].data == b.particles[i].data);
    }

    assert(a.meshRender.size() == b.meshRender.size());
    for (size_t i = 0; i < a.meshRender.size(); ++i) {
        assert(a.meshRender[i].path == b.meshRender[i].path && a.meshRender[i].cullMode == b.meshRender[i].cullMode &&
               a.meshRender[i].shadingMode == b.meshRender[i].shadingMode &&
               a.meshRender[i].textureFilter == b.meshRender[i].textureFilter &&
               a.meshRender[i].materialTransparency == b.meshRender[i].materialTransparency &&
               eqF(a.meshRender[i].transparency, b.meshRender[i].transparency));
    }

    assert(a.environments.size() == b.environments.size());
    for (size_t i = 0; i < a.environments.size(); ++i) {
        const auto &ea = a.environments[i], &eb = b.environments[i];
        assert(ea.path == eb.path && ea.enabled == eb.enabled && eqF(ea.brightness, eb.brightness) &&
               eqF(ea.contrast, eb.contrast) && eqF(ea.saturation, eb.saturation) &&
               ea.backgroundMode == eb.backgroundMode && ea.skyTexture == eb.skyTexture &&
               eqF(ea.skyEnergy, eb.skyEnergy) && eqV3(ea.skyRotation, eb.skyRotation) &&
               eqArr(ea.background, eb.background) && eqArr(ea.ambientColor, eb.ambientColor) &&
               eqF(ea.ambientEnergy, eb.ambientEnergy) && eqF(ea.exposure, eb.exposure) &&
               ea.tonemapMode == eb.tonemapMode && ea.fogEnabled == eb.fogEnabled &&
               eqF(ea.fogDensity, eb.fogDensity) && eqF(ea.fogEnergy, eb.fogEnergy) &&
               eqF(ea.fogHeight, eb.fogHeight) && eqF(ea.fogHeightDensity, eb.fogHeightDensity) &&
               eqArr(ea.fogColor, eb.fogColor));
    }

    assert(a.signalConnections.size() == b.signalConnections.size());
    for (size_t i = 0; i < a.signalConnections.size(); ++i) {
        const auto &ca = a.signalConnections[i], &cb = b.signalConnections[i];
        assert(ca.sourcePath == cb.sourcePath && ca.targetPath == cb.targetPath &&
               ca.signal == cb.signal && ca.method == cb.method &&
               ca.emittedArguments == cb.emittedArguments && ca.unbindArguments == cb.unbindArguments &&
               ca.once == cb.once && ca.deferred == cb.deferred &&
               ca.boundArguments.size() == cb.boundArguments.size());
        for (size_t j = 0; j < ca.boundArguments.size(); ++j)
            assert(eqSceneVal(ca.boundArguments[j], cb.boundArguments[j]));
    }

    assert(a.childOrders.size() == b.childOrders.size());
    for (size_t i = 0; i < a.childOrders.size(); ++i)
        assert(a.childOrders[i].parent == b.childOrders[i].parent && a.childOrders[i].names == b.childOrders[i].names);

    assert(a.surfaces.size() == b.surfaces.size());
    for (size_t i = 0; i < a.surfaces.size(); ++i)
        assert(a.surfaces[i].path == b.surfaces[i].path && a.surfaces[i].owner == b.surfaces[i].owner && a.surfaces[i].index == b.surfaces[i].index);

    assert(a.materials.size() == b.materials.size());
    for (size_t i = 0; i < a.materials.size(); ++i) {
        const auto &ma = a.materials[i], &mb = b.materials[i];
        assert(ma.id == mb.id && ma.texture == mb.texture && eqV4(ma.albedo, mb.albedo) &&
               eqV4(ma.emission, mb.emission) && ma.emissionEnabled == mb.emissionEnabled &&
               eqF(ma.energy, mb.energy) && eqF(ma.metallic, mb.metallic) &&
               eqF(ma.roughness, mb.roughness) && ma.transparency == mb.transparency &&
               ma.depthDrawMode == mb.depthDrawMode);
    }

    assert(a.materialLinks.size() == b.materialLinks.size());
    for (size_t i = 0; i < a.materialLinks.size(); ++i)
        assert(a.materialLinks[i].path == b.materialLinks[i].path &&
               a.materialLinks[i].material == b.materialLinks[i].material &&
               a.materialLinks[i].overrideAll == b.materialLinks[i].overrideAll);

    assert(a.genericNodes.size() == b.genericNodes.size());
    for (size_t i = 0; i < a.genericNodes.size(); ++i)
        assert(a.genericNodes[i].path == b.genericNodes[i].path && a.genericNodes[i].type == b.genericNodes[i].type &&
               a.genericNodes[i].visible == b.genericNodes[i].visible);

    assert(a.uiNodes.size() == b.uiNodes.size());
    for (size_t i = 0; i < a.uiNodes.size(); ++i) {
        const auto &ua = a.uiNodes[i], &ub = b.uiNodes[i];
        assert(ua.authoredLayout == ub.authoredLayout && eqV4(ua.anchors, ub.anchors) && eqV4(ua.offsets, ub.offsets) &&
               ua.growH == ub.growH && ua.growV == ub.growV && ua.minimumByLocale.size() == ub.minimumByLocale.size());
        for (const auto& [k, v] : ua.minimumByLocale) {
            assert(ub.minimumByLocale.count(k) && eqV2(v, ub.minimumByLocale.at(k)));
        }
        assert(ua.path == ub.path && ua.type == ub.type && ua.visible == ub.visible &&
               eqF(ua.left, ub.left) && eqF(ua.top, ub.top) && eqF(ua.right, ub.right) && eqF(ua.bottom, ub.bottom) &&
               eqV2(ua.scale, ub.scale) && eqV2(ua.pivot, ub.pivot) && eqF(ua.rotation, ub.rotation) &&
               eqV4(ua.modulate, ub.modulate) && eqV4(ua.selfModulate, ub.selfModulate) &&
               eqV4(ua.color, ub.color) && eqV4(ua.fontColor, ub.fontColor) &&
               ua.fontSize == ub.fontSize && ua.horizontalAlignment == ub.horizontalAlignment &&
               ua.verticalAlignment == ub.verticalAlignment && ua.zIndex == ub.zIndex &&
               ua.mouseFilter == ub.mouseFilter && ua.focusMode == ub.focusMode && ua.disabled == ub.disabled &&
               ua.maxLinesVisible == ub.maxLinesVisible && ua.visibleCharacters == ub.visibleCharacters &&
               eqF(ua.visibleRatio, ub.visibleRatio) && eqV4(ua.patchMargins, ub.patchMargins) &&
               eqF(ua.patchScale, ub.patchScale) && ua.patchDrawCenter == ub.patchDrawCenter &&
               ua.fontResourcePath == ub.fontResourcePath && ua.texturePath == ub.texturePath && ua.text == ub.text);
    }

    assert(a.managers.size() == b.managers.size());
    for (size_t i = 0; i < a.managers.size(); ++i) {
        const auto &ma = a.managers[i], &mb = b.managers[i];
        assert(ma.path == mb.path && ma.type == mb.type && ma.scriptPath == mb.scriptPath &&
               ma.bindings.size() == mb.bindings.size());
        for (size_t j = 0; j < ma.bindings.size(); ++j) assert(eqBinding(ma.bindings[j], mb.bindings[j]));
    }

    assert(a.resources.size() == b.resources.size());
    for (size_t i = 0; i < a.resources.size(); ++i) {
        const auto &ra = a.resources[i], &rb = b.resources[i];
        assert(ra.id == rb.id && ra.scriptPath == rb.scriptPath && ra.props.size() == rb.props.size());
        for (size_t j = 0; j < ra.props.size(); ++j) assert(eqBinding(ra.props[j], rb.props[j]));
    }

    assert(a.speakers.size() == b.speakers.size());
    for (size_t i = 0; i < a.speakers.size(); ++i) {
        const auto &sa = a.speakers[i], &sb = b.speakers[i];
        assert(sa.path == sb.path && sa.streamPath == sb.streamPath && eqF(sa.volumeDb, sb.volumeDb) &&
               eqF(sa.pitchScale, sb.pitchScale) && sa.bus == sb.bus && sa.autoplay == sb.autoplay &&
               sa.looping == sb.looping && sa.maxPolyphony == sb.maxPolyphony);
    }

    assert(a.audioBuses.size() == b.audioBuses.size());
    for (size_t i = 0; i < a.audioBuses.size(); ++i)
        assert(a.audioBuses[i].name == b.audioBuses[i].name && a.audioBuses[i].send == b.audioBuses[i].send &&
               eqF(a.audioBuses[i].volumeDb, b.audioBuses[i].volumeDb) && a.audioBuses[i].mute == b.audioBuses[i].mute);

    assert(a.audioLowPass.size() == b.audioLowPass.size());
    for (size_t i = 0; i < a.audioLowPass.size(); ++i)
        assert(a.audioLowPass[i].bus == b.audioLowPass[i].bus && a.audioLowPass[i].slot == b.audioLowPass[i].slot &&
               eqF(a.audioLowPass[i].effect.cutoff_hz, b.audioLowPass[i].effect.cutoff_hz) &&
               eqF(a.audioLowPass[i].effect.resonance, b.audioLowPass[i].effect.resonance) &&
               a.audioLowPass[i].effect.enabled == b.audioLowPass[i].effect.enabled);

    assert(a.audioServerProperties.size() == b.audioServerProperties.size());
    for (size_t i = 0; i < a.audioServerProperties.size(); ++i) {
        const auto &pa = a.audioServerProperties[i], &pb = b.audioServerProperties[i];
        assert(pa.name == pb.name && pa.className == pb.className && pa.hintString == pb.hintString &&
               pa.type == pb.type && pa.hint == pb.hint && pa.usage == pb.usage);
    }

    assert(a.projectSettings.size() == b.projectSettings.size());
    for (size_t i = 0; i < a.projectSettings.size(); ++i)
        assert(a.projectSettings[i].name == b.projectSettings[i].name &&
               eqSceneVal(a.projectSettings[i].value, b.projectSettings[i].value));

    assert(a.colliders.size() == b.colliders.size());
    for (size_t i = 0; i < a.colliders.size(); ++i) {
        const auto &ca = a.colliders[i], &cb = b.colliders[i];
        assert(ca.bodyPath == cb.bodyPath && ca.shapePath == cb.shapePath && ca.kind == cb.kind &&
               eqArr(ca.transform, cb.transform) && eqV3(ca.size, cb.size) &&
               eqF(ca.radius, cb.radius) && eqF(ca.height, cb.height) && eqVecF(ca.triangles, cb.triangles));
    }

    assert(a.physicsStates.size() == b.physicsStates.size());
    for (size_t i = 0; i < a.physicsStates.size(); ++i)
        assert(a.physicsStates[i].path == b.physicsStates[i].path && a.physicsStates[i].layer == b.physicsStates[i].layer &&
               a.physicsStates[i].mask == b.physicsStates[i].mask && a.physicsStates[i].disabled == b.physicsStates[i].disabled);

    assert(a.musicTracks.size() == b.musicTracks.size());
    for (size_t i = 0; i < a.musicTracks.size(); ++i) {
        const auto &ta = a.musicTracks[i], &tb = b.musicTracks[i];
        assert(ta.trackName == tb.trackName && ta.audioPath == tb.audioPath &&
               ta.audioSecondLoopPath == tb.audioSecondLoopPath && ta.batchIndex == tb.batchIndex &&
               eqF(ta.defaultLowPassHz, tb.defaultLowPassHz) && eqF(ta.bpmIncrement, tb.bpmIncrement));
    }

    assert(a.nodes.size() == b.nodes.size());
    for (size_t i = 0; i < a.nodes.size(); ++i) {
        const auto &na = a.nodes[i], &nb = b.nodes[i];
        assert(na.path == nb.path && na.type == nb.type && na.text == nb.text &&
               na.fontResourcePath == nb.fontResourcePath && eqV4(na.modulate, nb.modulate) &&
               eqV4(na.fontColor, nb.fontColor) && na.fontSize == nb.fontSize && eqF(na.pixelSize, nb.pixelSize) &&
               na.horizontalAlignment == nb.horizontalAlignment && na.verticalAlignment == nb.verticalAlignment &&
               eqF(na.lineSpacing, nb.lineSpacing) && na.shaded == nb.shaded && na.noDepthTest == nb.noDepthTest &&
               eqF(na.transparency, nb.transparency) && na.visible == nb.visible && eqArr(na.transform, nb.transform));
    }

    assert(a.instances.size() == b.instances.size());
    for (size_t i = 0; i < a.instances.size(); ++i) {
        const auto &ia = a.instances[i], &ib = b.instances[i];
        assert(ia.path == ib.path && ia.meshFile == ib.meshFile && ia.overrideTexture == ib.overrideTexture &&
               ia.blendMode == ib.blendMode && ia.layers == ib.layers && ia.visible == ib.visible &&
               eqF(ia.visibilityRangeEnd, ib.visibilityRangeEnd) && eqArr(ia.transform, ib.transform));
    }

    assert(a.lights.size() == b.lights.size());
    for (size_t i = 0; i < a.lights.size(); ++i) {
        const auto &la = a.lights[i], &lb = b.lights[i];
        assert(la.path == lb.path &&
               eqF(la.position[0], lb.position[0]) && eqF(la.position[1], lb.position[1]) && eqF(la.position[2], lb.position[2]) &&
               eqF(la.color[0], lb.color[0]) && eqF(la.color[1], lb.color[1]) && eqF(la.color[2], lb.color[2]) &&
               eqF(la.energy, lb.energy) && eqF(la.range, lb.range) && eqF(la.attenuation, lb.attenuation) &&
               la.visible == lb.visible && la.cullMask == lb.cullMask && la.negative == lb.negative &&
               la.shadow == lb.shadow && la.directional == lb.directional &&
               eqF(la.direction[0], lb.direction[0]) && eqF(la.direction[1], lb.direction[1]) && eqF(la.direction[2], lb.direction[2]));
    }

    assert(a.skins.size() == b.skins.size());
    for (size_t i = 0; i < a.skins.size(); ++i) {
        const auto &sa = a.skins[i], &sb = b.skins[i];
        assert(sa.path == sb.path && sa.file == sb.file && sa.skeleton == sb.skeleton && sa.binds.size() == sb.binds.size());
        for (size_t j = 0; j < sa.binds.size(); ++j)
            assert(sa.binds[j].bone == sb.binds[j].bone && eqArr(sa.binds[j].transform, sb.binds[j].transform));
    }

    assert(a.boneAttachments.size() == b.boneAttachments.size());
    for (size_t i = 0; i < a.boneAttachments.size(); ++i)
        assert(a.boneAttachments[i].path == b.boneAttachments[i].path &&
               a.boneAttachments[i].skeleton == b.boneAttachments[i].skeleton &&
               a.boneAttachments[i].bone == b.boneAttachments[i].bone);

    assert(a.bonePoses.size() == b.bonePoses.size());
    for (size_t i = 0; i < a.bonePoses.size(); ++i)
        assert(a.bonePoses[i].skeleton == b.bonePoses[i].skeleton &&
               a.bonePoses[i].bone == b.bonePoses[i].bone &&
               eqArr(a.bonePoses[i].transform, b.bonePoses[i].transform));
}

void assertAutoplaysEqual(const AutoplaySet& a, const AutoplaySet& b) {
    assert(a.animations.size() == b.animations.size());
    for (size_t i = 0; i < a.animations.size(); ++i) {
        const auto &aa = a.animations[i], &ab = b.animations[i];
        assert(aa.playerPath == ab.playerPath && aa.animationName == ab.animationName &&
               eqF(aa.speedScale, ab.speedScale) && aa.loop == ab.loop &&
               eqF(aa.length, ab.length) && aa.autoplay == ab.autoplay &&
               aa.tracks.size() == ab.tracks.size() &&
               aa.methodCalls.size() == ab.methodCalls.size() &&
               aa.audioCalls.size() == ab.audioCalls.size());
        for (size_t t = 0; t < aa.tracks.size(); ++t) {
            const auto &ta = aa.tracks[t], &tb = ab.tracks[t];
            assert(ta.type == tb.type && ta.targetPath == tb.targetPath && ta.property == tb.property &&
                   ta.valueWidth == tb.valueWidth && ta.interpMode == tb.interpMode &&
                   eqVecF(ta.times, tb.times) && eqVecF(ta.values, tb.values) &&
                   ta.updateMode == tb.updateMode && eqVecF(ta.transitions, tb.transitions) &&
                   ta.loopWrap == tb.loopWrap && eqF(ta.clipLength, tb.clipLength) &&
                   ta.propKind == tb.propKind && ta.isBezier == tb.isBezier && ta.isStep == tb.isStep);
        }
        for (size_t m = 0; m < aa.methodCalls.size(); ++m) {
            const auto &ca = aa.methodCalls[m], &cb = ab.methodCalls[m];
            assert(ca.targetPath == cb.targetPath && eqF(ca.time, cb.time) && ca.method == cb.method &&
                   ca.argsRaw == cb.argsRaw && ca.deferred == cb.deferred &&
                   ca.arguments.has_value() == cb.arguments.has_value());
            if (ca.arguments) {
                assert(ca.arguments->size() == cb.arguments->size());
                for (size_t k = 0; k < ca.arguments->size(); ++k)
                    assert(eqSceneVal((*ca.arguments)[k], (*cb.arguments)[k]));
            }
        }
        for (size_t c = 0; c < aa.audioCalls.size(); ++c) {
            const auto &ca = aa.audioCalls[c], &cb = ab.audioCalls[c];
            assert(ca.targetPath == cb.targetPath && eqF(ca.time, cb.time) && ca.streamPath == cb.streamPath &&
                   eqF(ca.startOffset, cb.startOffset) && eqF(ca.endOffset, cb.endOffset));
        }
    }
}

} // namespace

int main(int argc, char** argv) {
    assert(argc >= 2);
    const fs::path contentDir(argv[1]);
    const fs::path scenesDir = contentDir / "scenes";

    int layoutsChecked = 0, autoplaysChecked = 0;
    for (const auto& entry : fs::directory_iterator(scenesDir)) {
        if (!entry.is_regular_file()) continue;
        const fs::path p = entry.path();
        const std::string ext = p.extension().string();
        if (ext == ".layout") {
            fs::path binPath = p;
            binPath.replace_extension(".blayout");
            assert(fs::exists(binPath));
            std::ifstream in(p);
            SceneLayout fromText, fromBin;
            std::string err;
            assert(loadSceneLayout(in, fromText, err));
            assert(loadSceneLayoutFromFile(binPath.string(), fromBin, err));
            assertLayoutsEqual(fromText, fromBin);
            ++layoutsChecked;
        } else if (ext == ".autoplay") {
            fs::path binPath = p;
            binPath.replace_extension(".bautoplay");
            assert(fs::exists(binPath));
            std::ifstream in(p);
            AutoplaySet fromText, fromBin;
            std::string err;
            assert(loadAutoplaySet(in, fromText, err));
            assert(loadAutoplaySetFromFile(binPath.string(), fromBin, err));
            assertAutoplaysEqual(fromText, fromBin);
            ++autoplaysChecked;
        }
    }
    assert(layoutsChecked >= 35 && autoplaysChecked >= 35);

    // Also verify AssetPack OBPK packs match loose files byte-for-byte on sampled entries.
    const fs::path assetsDir = contentDir / "assets";
    AssetPackRegistry::instance().openFromAssetsDir(assetsDir.string());
    assert(AssetPackRegistry::instance().meshes.isOpen());
    assert(AssetPackRegistry::instance().skins.isOpen());
    assert(AssetPackRegistry::instance().fonts.isOpen());
    assert(AssetPackRegistry::instance().textures.isOpen());

    int packVerified = 0;
    auto verifyPackDir = [&](const AssetPack& pack, const fs::path& dir, const char* reqExt) {
        int checked = 0;
        for (const auto& e : fs::directory_iterator(dir)) {
            if (!e.is_regular_file() || e.path().extension() != reqExt) continue;
            std::vector<uint8_t> packedBytes;
            assert(pack.readBytes(e.path().filename().string(), packedBytes));
            std::ifstream f(e.path(), std::ios::binary);
            std::vector<uint8_t> looseBytes((std::istreambuf_iterator<char>(f)), std::istreambuf_iterator<char>());
            assert(packedBytes == looseBytes);
            ++checked; ++packVerified;
            if (checked >= 10) break;
        }
        assert(checked > 0);
    };
    verifyPackDir(AssetPackRegistry::instance().meshes, assetsDir / "meshes", ".mesh");
    verifyPackDir(AssetPackRegistry::instance().skins, assetsDir / "skins", ".skin");
    verifyPackDir(AssetPackRegistry::instance().fonts, assetsDir / "fonts", ".r8");
    verifyPackDir(AssetPackRegistry::instance().textures, assetsDir / "textures", ".gxt");
    AssetPackRegistry::instance().closeAll();

    std::printf("PASS: %d .blayout + %d .bautoplay 100%% field-for-field equal; %d OBPK pack samples byte-identical\n",
                layoutsChecked, autoplaysChecked, packVerified);
    return 0;
}
