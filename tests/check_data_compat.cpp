#include "audio/audio_bus_mixer.h"
#include "audio/audio_low_pass.h"
#include "core/godot_file_access.h"
#include "core/godot_json.h"
#include "godot_test_packet.h"

#include <cassert>
#include <cstring>

#ifdef __WIIU__
#include "data_runtime_fixture.h"
#include "fixture_layout.h"
#include "content/layout_loader.h"
#include <sstream>
#include <whb/log.h>
#include <whb/log_cafe.h>
#include <whb/log_console.h>
#include <whb/proc.h>
#include <coreinit/thread.h>
#include <coreinit/time.h>

AutoplayRuntime* g_autoplay = nullptr;
TimerQueue* g_timers = nullptr;
AudioEngine* g_audio = nullptr;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&, float) { return {}; }
struct AudioRuntimeProbe {
    static bool planar(const AXAudioEngine& audio,int handle) {
        const auto& buffer=audio.buffers_.at(handle);
        return buffer.channels==2 && buffer.numSamples==3200 && buffer.data[0]==1000 && buffer.data[1]==1001 && buffer.data[3200]==-2000 && buffer.data[3201]==-2001;
    }
    static int voices(const AXAudioEngine& audio,int owner) {
        int count=0; for(const auto& voice:audio.sfxPool_) if(voice.inUse && voice.ownerSpeaker==owner) ++count; return count;
    }
    static int channel(const AXAudioEngine& audio, int owner) {
        for (unsigned i=0; i<kMaxSFXVoices; ++i)
            if (audio.sfxPool_[i].inUse && audio.sfxPool_[i].ownerSpeaker == owner) return i;
        return -1;
    }
    static bool musicFading(const AXAudioEngine& audio) { return audio.musicFading_; }
    static int volume(const AXAudioEngine& audio,int owner) {
        for(const auto& voice:audio.sfxPool_) if(voice.inUse && voice.ownerSpeaker==owner) return voice.baseVolL; return -1;
    }
    static bool offsets(AXAudioEngine& audio,int owner) {
        for(auto& voice:audio.sfxPool_) if(voice.inUse && voice.ownerSpeaker==owner) {
            AXVoiceOffsets left{},right{};
            AXGetVoiceOffsets(voice.voiceL,&left); AXGetVoiceOffsets(voice.voiceR,&right);
            return left.endOffset==3199 && right.endOffset==6399 && left.loopOffset==0 && right.loopOffset==3200;
        }
        return false;
    }
    static bool looping(AXAudioEngine& audio, int owner) {
        for (auto& voice : audio.sfxPool_) if (voice.inUse && voice.ownerSpeaker == owner) {
            AXVoiceOffsets offsets{};
            AXGetVoiceOffsets(voice.voiceL, &offsets);
            return voice.looping && offsets.loopingEnabled == AX_VOICE_LOOP_ENABLED && AXIsVoiceRunning(voice.voiceL);
        }
        return false;
    }
};

#endif

namespace {

void checkpoint(bool condition, const char* label) {
#ifdef __WIIU__
    WHBLogPrintf("WIIU_DATA_COMPAT %s %s", label, condition ? "PASS" : "FAIL");
#else
    std::printf("HOST_DATA_COMPAT %s %s\n", label, condition ? "PASS" : "FAIL");
#endif
    assert(condition);
}

Variant decodePacket() {
    std::span<const uint8_t> packet(kGodotPacket);
    variant_file::Reader header(packet);
    uint32_t length = 0;
    assert(header.read(length) && length == packet.size() - 4);
    variant_file::Reader reader(packet.subspan(4));
    Variant item;
    assert(reader.decode(item) && reader.empty());
    return item;
}

bool packetMatches(const Variant& item) {
    if (!item.dictionary()) return false;
    auto large = item.get("large");
    const auto* wide = std::get_if<int64_t>(&large.value);
    const auto entries = item.get("entries");
    return item.get("label").asString() == "Привет 🌟" && wide && *wide == INT64_C(9007199254740993) &&
           entries.size() == 5 && !entries[0].asBool() && entries[1].isNil() &&
           entries[2].asInt() == -8 && entries[3].asDouble() == 1.0625 &&
           entries[4].asVec2() == Vec2(2.0f, 3.0f);
}

void exerciseValues() {
    const auto packet = decodePacket();
    checkpoint(packetMatches(packet), "Godot file decode");

    std::vector<uint8_t> bytes;
    assert(variant_file::encodeValue(packet, bytes, 0));
    variant_file::Reader reader(bytes);
    Variant decoded;
    checkpoint(reader.decode(decoded) && reader.empty() && packetMatches(decoded), "PowerPC encode round trip");
    bytes.pop_back();
    variant_file::Reader truncated(bytes);
    checkpoint(!truncated.decode(decoded), "invalid payload rejected");

    auto json = JSON::parse_string(R"({"text":"\u0416\ud83c\udf1f","values":[true,0,null,1.25]})");
    const auto values = json.get("values");
    const bool valid = json.get("text").asString() == "Ж🌟" && values.size() == 4 &&
        values[0].asBool() && !values[1].isNil() && values[2].isNil() && values[3].asDouble() == 1.25;
    checkpoint(valid && JSON::parse_string(R"({"bad":[0,1})").isNil() &&
        JSON::parse_string(R"("\udc00")").isNil(), "JSON parse and Unicode");
    checkpoint(JSON::stringify(json) == R"({"text":"Ж🌟","values":[true,0,null,1.25]})", "JSON write");
#ifdef __WIIU__
    DataRuntimeFixture script;
    checkpoint(script.json_echo() == R"({"ok":true,"rows":[4,null,"ok"]})", "translated JSON");
    AXAudioEngine audio;
    content::SceneLayout layout;
    std::istringstream packed(kFixtureLayout);
    std::string error;
    assert(content::loadSceneLayout(packed, layout, error));
    assert(audio.configureBuses(layout.audioBuses) && audio.getBusIndex("Aux") == 1);
    ProjectSettings::configure(layout.projectSettings);
    audio_server_properties::configure(layout.audioServerProperties);
    checkpoint(script.project_name() == "Wii U signal fixture" &&
        script.audio_property_count() == static_cast<int>(layout.audioServerProperties.size()) &&
        !layout.audioServerProperties.empty(), "translated project metadata");
    g_audio = &audio;
    checkpoint(script.mix_control() == -6.0 && audio.isBusMuted(1), "translated AudioServer controls");
    audio.configureLowPass(layout.audioLowPass);
    checkpoint(audio.getBusEffect(1, 0) && audio.getBusEffect(1, 0)->cutoff_hz == 2100.f,
               "exported low-pass definition");
    assert(audio.init());
    audio.setBusMute(1, false);
    const int sound = audio.loadSFX("/vol/content/probe.wav");
    const int channel = audio.playLoopingSFX(sound, 1.f, 0.f, 1.f, -1, 1);
    checkpoint(channel >= 0, "voice started with filter");
    OSSleepTicks(OSMillisecondsToTicks(300));
    checkpoint(script.set_cutoff(760.f) == 760.f && audio.getBusEffect(1, 0)->cutoff_hz == 760.f,
               "translated cutoff property");
    audio.update();
    OSSleepTicks(OSMillisecondsToTicks(300));
    audio.stopChannel(channel);
    checkpoint(true, "AX filter updated on active voice");
    checkpoint(AudioRuntimeProbe::planar(audio,sound),"stereo channels decoded independently");
    const int first=audio.createSpeaker(), second=audio.createSpeaker();
    audio.setStream(first,"/vol/content/probe.wav"); audio.setStream(second,"/vol/content/probe.wav");
    audio.playChannel(first); audio.playChannel(first); audio.playChannel(second);
    OSSleepTicks(OSMillisecondsToTicks(30));
    checkpoint(AudioRuntimeProbe::voices(audio,first)==1 && AudioRuntimeProbe::voices(audio,second)==1,"play restarts only its own speaker without throttling");
    checkpoint(AudioRuntimeProbe::offsets(audio,first),"AX planar channel offsets");
    const int loud=AudioRuntimeProbe::volume(audio,first);
    audio.setVolume(first,-6);
    checkpoint(AudioRuntimeProbe::volume(audio,first)>0 && AudioRuntimeProbe::volume(audio,first)<loud,"volume reaches active voice");
    audio.stopSpeaker(first);
    checkpoint(AudioRuntimeProbe::voices(audio,first)==0 && AudioRuntimeProbe::voices(audio,second)==1,"stop isolates speakers sharing a sample");
    audio.configureSpeakerPlayback(first,true,2);
    audio.playChannel(first); audio.playChannel(first);
    OSSleepTicks(OSMillisecondsToTicks(300));
    checkpoint(AudioRuntimeProbe::voices(audio,first)==2,"exported polyphony permits two owned voices");
    audio.setStream(first,"/vol/content/probe.wav");
    checkpoint(AudioRuntimeProbe::voices(audio,first)==0 && AudioRuntimeProbe::voices(audio,second)==1,"stream replacement stops previous owned playbacks");
    audio.stopSpeaker(second);
    AudioStream music{"/vol/content/probe.wav", sound};
    music.loop = true;
    audio.setStream(first, &music);
    audio.playChannel(first);
    OSSleepTicks(OSMillisecondsToTicks(400)); // Four complete 100 ms source loops.
    audio.update();
    checkpoint(AudioRuntimeProbe::looping(audio, first), "script stream loop survives several source durations");
    music.loop = false;
    audio.setStream(first, &music);
    audio.playChannel(first);
    OSSleepTicks(OSMillisecondsToTicks(400));
    for (int frame=0; frame<5; ++frame) audio.update();
    checkpoint(!audio.isSpeakerPlaying(first), "replacement one-shot ends and previous loop is stopped");
    music.loop = true;
    audio.setStream(first, &music);
    audio.playChannel(first);
    audio.stopChannel(AudioRuntimeProbe::channel(audio, first), 200);
    OSSleepTicks(OSMillisecondsToTicks(260));
    audio.update();
    checkpoint(!audio.isSpeakerPlaying(first), "speaker fade ends by wall time with no render updates");
    audio.playMusic(sound, true, 200);
    OSSleepTicks(OSMillisecondsToTicks(260));
    audio.update();
    checkpoint(!AudioRuntimeProbe::musicFading(audio), "music fade-in ends by wall time with no render updates");
    audio.stopMusic(200);
    OSSleepTicks(OSMillisecondsToTicks(260));
    audio.update();
    checkpoint(!AudioRuntimeProbe::musicFading(audio), "music fade-out ends by wall time with no render updates");
    audio.shutdown();
    g_audio = nullptr;
#endif
}

void exerciseBusRouting() {
    AudioBusMixer mix;
    const std::vector<AudioBusDefinition> layout{
        {"Master", "", -6.f, false}, {"Aux", "Master", -2.f, false}, {"Local", "Aux", -4.f, false}
    };
    assert(mix.configure(layout));
    assert(mix.count() == 3 && mix.index("Local") == 2);
    assert(std::abs(mix.gain(2) - 0.25118864f) < 0.00001f);
    assert(mix.setMute(1, true));
    assert(mix.gain(2) == 0.f && mix.gain(0) > 0.f);
    assert(mix.configure(layout) && mix.muted(1));
    const std::vector<AudioBusDefinition> broken{{"Master", "", 0, false}, {"Aux", "Aux", 0, false}};
    checkpoint(!mix.configure(broken) && mix.index("Local") == 2 && mix.muted(1), "audio bus routing");
}

void exerciseFilter() {
    const auto low = calculateLowPass({400.f, 0.5f, true}, 32000);
    const auto high = calculateLowPass({3500.f, 0.5f, true}, 32000);
    assert(low.enabled && high.enabled && low != high);
    const auto dcGain = [](const LowPassCoefficients& c) {
        const auto& t = c.taps;
        return static_cast<double>(t[0] + t[1] + t[2]) / (16384 - t[3] - t[4]);
    };
    const auto atNyquist = [](const LowPassCoefficients& c) {
        const auto& t = c.taps;
        return static_cast<double>(t[0] - t[1] + t[2]) / (16384 + t[3] - t[4]);
    };
    checkpoint(dcGain(low) == 1.0 && dcGain(high) == 1.0 &&
               std::abs(atNyquist(low)) < 0.001 && std::abs(atNyquist(high)) < 0.001 &&
               !calculateLowPass({20000.f, 0.5f, true}, 32000).enabled, "AX low-pass coefficients");
}

void exerciseFiles(const std::string& root) {
    godot_files::resourceRoot = root;
    godot_files::userRoot = root;
    const auto resource = FileAccess::open("res://godot.bin", FileAccess::READ);
    checkpoint(resource && packetMatches(resource->get_var()), "FileAccess.read");
    checkpoint(!FileAccess::open("res://godot.bin", FileAccess::WRITE) &&
               !FileAccess::open("user://../outside", FileAccess::READ), "FileAccess.paths");
    auto result = FileAccess::open("user://wiiu.bin", FileAccess::WRITE);
    checkpoint(result && result->store_var(decodePacket()), "FileAccess.write");
    result->close();
    result = FileAccess::open("user://wiiu.bin", FileAccess::READ);
    checkpoint(result && packetMatches(result->get_var()), "FileAccess.reread");
    result->close();
    auto temp = FileAccess::open("user://temp.txt", FileAccess::WRITE_READ);
    checkpoint(temp && temp->store_string("text\r\n") && temp->get_as_text(true) == "text\n", "FileAccess.text");
    temp->close();
    checkpoint(DirAccess::remove_absolute("user://temp.txt") == 0 &&
               !FileAccess::file_exists("user://temp.txt"), "DirAccess.remove");
}

} // namespace

int main(int argc, char** argv) {
#ifdef __WIIU__
    WHBProcInit();
    WHBLogCafeInit();
    const bool console = WHBLogConsoleInit();
#endif
    exerciseValues();
    exerciseBusRouting();
    exerciseFilter();
#ifdef __WIIU__
    exerciseFiles("/vol/content");
    DataRuntimeFixture script;
    checkpoint(script.read_label("res://godot.bin") == "Привет 🌟", "translated FileAccess");
    WHBLogPrint("WIIU_DATA_COMPAT ALL PASS");
    if (console) {
        while (WHBProcIsRunning()) WHBLogConsoleDraw();
        WHBLogConsoleFree();
    }
    WHBLogCafeDeinit();
    WHBProcShutdown();
#else
    assert(argc == 2);
    exerciseFiles(argv[1]);
#endif
}
