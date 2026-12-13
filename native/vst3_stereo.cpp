// Optional device-free reference host for the stereo component-state profile.
#include "vst3_host_primitives.hpp"
#include <pluginterfaces/base/ipluginbase.h>
#include <pluginterfaces/vst/ivstcomponent.h>
#include <pluginterfaces/vst/ivstaudioprocessor.h>
#include <pluginterfaces/vst/ivstparameterchanges.h>
#include <pluginterfaces/vst/vstspeaker.h>

#ifdef _WIN32
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#else
#include <CoreFoundation/CoreFoundation.h>
#include <CommonCrypto/CommonDigest.h>
#endif

#include <array>
#include <bit>
#include <charconv>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>

using namespace Steinberg;
using namespace Steinberg::Vst;
using tonepak::need;
namespace fs = std::filesystem;

namespace {
constexpr char protocol[] = "tonepak-vst3-offline-stereo-1";
constexpr int block_frames = 128, warmup_blocks = 32, signal_blocks = 128;
constexpr std::size_t state_limit = 65536, sample_count = 2 * block_frames * signal_blocks;
static_assert(std::endian::native == std::endian::little && sizeof(float) == 4);

std::string hex(const unsigned char* bytes, std::size_t size, bool upper = false) {
    const char* digits = upper ? "0123456789ABCDEF" : "0123456789abcdef";
    std::string output;
    output.reserve(size * 2);
    for (std::size_t i = 0; i < size; ++i) {
        output += digits[bytes[i] >> 4];
        output += digits[bytes[i] & 15];
    }
    return output;
}

std::string sha(const void* data, std::size_t size) {
    std::array<unsigned char, 32> digest{};
#ifdef _WIN32
    BCRYPT_ALG_HANDLE algorithm{};
    need(BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) == 0, "SHA-256 provider");
    const auto result = BCryptHash(algorithm, nullptr, 0,
        const_cast<PUCHAR>(static_cast<const UCHAR*>(data)), static_cast<ULONG>(size),
        digest.data(), static_cast<ULONG>(digest.size()));
    BCryptCloseAlgorithmProvider(algorithm, 0);
    need(result == 0, "SHA-256 calculation");
#else
    CC_SHA256(data, static_cast<CC_LONG>(size), digest.data());
#endif
    return hex(digest.data(), digest.size());
}

std::string utf8(const fs::path& path) {
    const auto value = path.u8string();
    return {value.begin(), value.end()};
}

void json_string(std::ostream& output, std::string_view value) {
    output << '"';
    for (unsigned char c : value) {
        if (c == '"' || c == '\\') output << '\\' << c;
        else if (c < 32) output << "\\u00" << hex(&c, 1);
        else output << c;
    }
    output << '"';
}

template<std::size_t Size>
std::string_view text(const char (&value)[Size]) {
    const auto end = std::find(value, value + Size, '\0');
    need(end != value + Size, "unterminated factory metadata");
    return {value, static_cast<std::size_t>(end - value)};
}

std::string class_id(const PClassInfo2& item) {
    return hex(reinterpret_cast<const unsigned char*>(item.cid), sizeof(TUID), true);
}

class Module {
#ifdef _WIN32
    HMODULE handle{};
#else
    CFBundleRef handle{};
#endif
    bool entered{};
    bool (*exit)(){};

    auto symbol(const char* name) const {
#ifdef _WIN32
        return GetProcAddress(handle, name);
#else
        const auto key = CFStringCreateWithCString(nullptr, name, kCFStringEncodingASCII);
        const auto address = CFBundleGetFunctionPointerForName(handle, key);
        CFRelease(key);
        return address;
#endif
    }

public:
    IPluginFactory* open(const fs::path& bundle) {
        need(bundle.is_absolute() && bundle.extension() == ".vst3", "absolute VST3 bundle required");
#ifdef _WIN32
        auto module = bundle / "Contents" / "x86_64-win" / bundle.filename();
        handle = LoadLibraryExW(module.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        need(handle, "Windows VST3 module load failed");
        const auto entry = reinterpret_cast<bool(*)()>(symbol("InitDll"));
        exit = reinterpret_cast<bool(*)()>(symbol("ExitDll"));
        need(bool(entry) == bool(exit), "incomplete Windows module lifecycle exports");
        if (entry) {
            entered = entry();
            need(entered, "InitDll refused");
        }
#else
        const auto url = CFURLCreateFromFileSystemRepresentation(nullptr,
            reinterpret_cast<const UInt8*>(bundle.c_str()), std::strlen(bundle.c_str()), true);
        need(url, "macOS bundle URL");
        handle = CFBundleCreate(nullptr, url);
        CFRelease(url);
        need(handle, "macOS bundle metadata");
        auto executable = CFBundleCopyExecutableURL(handle);
        need(executable, "macOS bundle executable URL");
        std::array<UInt8, 4096> path{};
        const auto represented = CFURLGetFileSystemRepresentation(executable, true, path.data(), path.size());
        CFRelease(executable);
        const fs::path expected = bundle / "Contents" / "MacOS" / bundle.stem();
        need(represented && fs::path(reinterpret_cast<const char*>(path.data())).lexically_normal() == expected.lexically_normal(),
             "macOS bundle executable differs from its indexed entry");
        need(CFBundleLoadExecutable(handle), "macOS VST3 module load failed");
        const auto entry = reinterpret_cast<bool(*)(CFBundleRef)>(symbol("bundleEntry"));
        exit = reinterpret_cast<bool(*)()>(symbol("bundleExit"));
        need(entry && exit, "macOS module lifecycle exports");
        entered = entry(handle);
        need(entered, "bundleEntry refused");
#endif
        const auto factory = reinterpret_cast<IPluginFactory*(*)()>(symbol("GetPluginFactory"));
        need(factory, "GetPluginFactory export required");
        return factory();
    }

    bool close() noexcept {
        const bool clean = !entered || exit();
        entered = false;
        if (!handle) return clean;
#ifdef _WIN32
        const bool unloaded = FreeLibrary(handle);
#else
        CFBundleUnloadExecutable(handle);
        CFRelease(handle);
        const bool unloaded = true;
#endif
        handle = nullptr;
        return clean && unloaded;
    }

    ~Module() { close(); }
};

struct AudioBuses {
    std::vector<SpeakerArrangement> arrangements;
    std::vector<AudioBusBuffers> buffers;
    int32 main_index = -1;
};

class Plugin {
    Module module;
    tonepak::Host host;
    IPluginFactory* factory{};
    IPluginFactory2* versioned_factory{};
    bool initialized{}, input_active{}, output_active{}, active{}, running{};

    void audio_buses(BusDirection direction, AudioBuses& result) {
        const auto count = component->getBusCount(kAudio, direction);
        need(count > 0 && count <= 16, "bounded audio bus count required");
        result.arrangements.resize(count);
        result.buffers.resize(count);
        for (int32 i = 0; i < count; ++i) {
            BusInfo info{};
            need(component->getBusInfo(kAudio, direction, i, info) == kResultOk, "audio bus metadata refused");
            need(processor->getBusArrangement(direction, i, result.arrangements[i]) == kResultOk, "audio bus arrangement refused");
            if (info.busType == kMain) {
                need(result.main_index < 0, "exactly one main bus per direction required");
                result.main_index = i;
                result.arrangements[i] = SpeakerArr::kStereo;
            }
        }
        need(result.main_index >= 0, "main audio bus missing");
    }

    void configure_activation(BusDirection direction, AudioBuses& result, bool& main_active) {
        for (int32 i = 0; i < static_cast<int32>(result.buffers.size()); ++i) {
            SpeakerArrangement arrangement{};
            need(processor->getBusArrangement(direction, i, arrangement) == kResultOk, "configured audio bus arrangement refused");
            const bool is_main = i == result.main_index;
            need(!is_main || arrangement == SpeakerArr::kStereo, "configured main bus must be stereo");
            result.buffers[i].numChannels = std::popcount(arrangement);
            need(component->activateBus(kAudio, direction, i, is_main) == kResultOk, "audio bus activation refused");
            if (is_main) main_active = true;
        }
        const auto event_count = component->getBusCount(kEvent, direction);
        need(event_count >= 0 && event_count <= 16, "bounded event bus count required");
        for (int32 i = 0; i < event_count; ++i) {
            need(component->activateBus(kEvent, direction, i, false) == kResultOk, "event bus deactivation refused");
        }
    }

public:
    IComponent* component{};
    IAudioProcessor* processor{};
    AudioBuses inputs, outputs;

    void open(const fs::path& bundle) {
        factory = module.open(bundle);
        need(factory, "VST3 factory required");
        need(factory->queryInterface(INLINE_UID_OF(IPluginFactory2), reinterpret_cast<void**>(&versioned_factory)) == kResultOk
             && versioned_factory, "versioned VST3 factory required");
    }

    std::vector<PClassInfo2> audio_classes() {
        const auto count = factory->countClasses();
        need(count > 0 && count <= 256, "bounded class count required");
        std::vector<PClassInfo2> classes;
        for (int32 i = 0; i < count; ++i) {
            PClassInfo2 item{};
            need(versioned_factory->getClassInfo2(i, &item) == kResultOk, "factory class metadata refused");
            if (text(item.category) == "Audio Module Class") classes.push_back(item);
        }
        return classes;
    }

    PClassInfo2 select(std::string_view expected_class, std::string_view version) {
        PClassInfo2 selected{};
        unsigned matches = 0;
        for (const auto& item : audio_classes()) {
            if (class_id(item) == expected_class) {
                selected = item;
                ++matches;
            }
        }
        need(matches == 1 && text(selected.version) == version, "native audio class/version differs from recipe");
        return selected;
    }

    void configure(PClassInfo2& selected) {
        need(factory->createInstance(selected.cid, INLINE_UID_OF(IComponent), reinterpret_cast<void**>(&component)) == kResultOk
             && component, "component creation refused");
        need(component->initialize(&host) == kResultOk, "component initialization refused");
        initialized = true;
        need(component->queryInterface(INLINE_UID_OF(IAudioProcessor), reinterpret_cast<void**>(&processor)) == kResultOk
             && processor, "audio processor required");
        need(processor->canProcessSampleSize(kSample32) == kResultOk, "Float32 processing refused");
        audio_buses(kInput, inputs);
        audio_buses(kOutput, outputs);
        need(processor->setBusArrangements(inputs.arrangements.data(), static_cast<int32>(inputs.arrangements.size()),
             outputs.arrangements.data(), static_cast<int32>(outputs.arrangements.size())) == kResultOk,
             "stereo bus arrangement refused");
        ProcessSetup setup{kOffline, kSample32, block_frames, 48000.0};
        need(processor->setupProcessing(setup) == kResultOk, "offline setup refused");
    }

    void activate() {
        configure_activation(kInput, inputs, input_active);
        configure_activation(kOutput, outputs, output_active);
        need(component->setActive(true) == kResultOk, "component activation refused");
        active = true;
    }

    void start() {
        need(processor->setProcessing(true) == kResultOk, "processing activation refused");
        running = true;
    }

    bool close() noexcept {
        bool clean = true;
        if (running) { clean = processor->setProcessing(false) == kResultOk && clean; running = false; }
        if (active) { clean = component->setActive(false) == kResultOk && clean; active = false; }
        if (output_active) {
            clean = component->activateBus(kAudio, kOutput, outputs.main_index, false) == kResultOk && clean;
            output_active = false;
        }
        if (input_active) {
            clean = component->activateBus(kAudio, kInput, inputs.main_index, false) == kResultOk && clean;
            input_active = false;
        }
        if (processor) { processor->release(); processor = nullptr; }
        if (initialized) { clean = component->terminate() == kResultOk && clean; initialized = false; }
        if (component) { component->release(); component = nullptr; }
        if (versioned_factory) { versioned_factory->release(); versioned_factory = nullptr; }
        if (factory) { factory->release(); factory = nullptr; }
        return module.close() && clean;
    }

    ~Plugin() { close(); }
};

std::vector<std::uint8_t> input_bytes(const fs::path& path, std::size_t limit) {
    need(path.is_absolute() && fs::is_regular_file(path), "absolute regular input required");
    std::ifstream stream(path, std::ios::binary);
    std::vector<std::uint8_t> bytes(limit + 1);
    stream.read(reinterpret_cast<char*>(bytes.data()), static_cast<std::streamsize>(bytes.size()));
    const auto read = static_cast<std::size_t>(stream.gcount());
    need(stream.eof() && !stream.bad() && read > 0 && read <= limit, "input extent differs from profile");
    bytes.resize(read);
    return bytes;
}

void output_bytes(const fs::path& path, const void* bytes, std::size_t size) {
    need(path.is_absolute(), "absolute output required");
#ifdef _WIN32
    const auto output = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    need(output != INVALID_HANDLE_VALUE, "exclusive output creation failed");
    DWORD written = 0;
    const bool saved = WriteFile(output, bytes, static_cast<DWORD>(size), &written, nullptr) && written == size;
    const bool closed = CloseHandle(output);
#else
    auto* output = std::fopen(path.c_str(), "wbx");
    need(output, "exclusive output creation failed");
    const bool saved = std::fwrite(bytes, 1, size, output) == size;
    const bool closed = std::fclose(output) == 0;
#endif
    need(saved && closed, "output write failed");
}

template<class Interface, const TUID& InterfaceId>
class BorrowedInterface : public Interface {
    uint32 references{1};
public:
    tresult PLUGIN_API queryInterface(const TUID id, void** output) override {
        if (!output) return kInvalidArgument;
        *output = nullptr;
        if (!tonepak::same(id, InterfaceId) && !tonepak::same(id, INLINE_UID_OF(FUnknown)))
            return kNoInterface;
        *output = static_cast<Interface*>(this);
        addRef();
        return kResultOk;
    }
    uint32 PLUGIN_API addRef() override { return ++references; }
    uint32 PLUGIN_API release() override { return references ? --references : 0; }
};

class OutputQueue final : public BorrowedInterface<IParamValueQueue, INLINE_UID_OF(IParamValueQueue)> {
    struct Point { int32 offset; ParamValue value; };
    std::array<Point, block_frames> points{};
    int32 count{};

public:
    ParamID id{};
    void reset(ParamID parameter) { id = parameter; count = 0; }
    ParamID PLUGIN_API getParameterId() override { return id; }
    int32 PLUGIN_API getPointCount() override { return count; }
    tresult PLUGIN_API getPoint(int32 index, int32& offset, ParamValue& value) override {
        if (index < 0 || index >= count) return kInvalidArgument;
        offset = points[index].offset;
        value = points[index].value;
        return kResultOk;
    }
    tresult PLUGIN_API addPoint(int32 offset, ParamValue value, int32& index) override {
        if (count == block_frames || offset < 0 || offset >= block_frames) return kInvalidArgument;
        index = count++;
        points[index] = {offset, value};
        return kResultOk;
    }
};

class OutputParameters final : public BorrowedInterface<IParameterChanges, INLINE_UID_OF(IParameterChanges)> {
    std::vector<OutputQueue> queues = std::vector<OutputQueue>(256);
    int32 count{};

public:
    void reset() { count = 0; }
    int32 PLUGIN_API getParameterCount() override { return count; }
    IParamValueQueue* PLUGIN_API getParameterData(int32 index) override {
        return index >= 0 && index < count ? &queues[index] : nullptr;
    }
    IParamValueQueue* PLUGIN_API addParameterData(const ParamID& id, int32& index) override {
        for (index = 0; index < count; ++index) {
            if (queues[index].id == id) return &queues[index];
        }
        if (count == static_cast<int32>(queues.size())) return nullptr;
        queues[count].reset(id);
        return &queues[count++];
    }
};

std::vector<float> process(Plugin& plugin, const std::vector<float>& source) {
    std::array<float, block_frames> left{}, right{}, out_left{}, out_right{};
    float* input_channels[] = {left.data(), right.data()};
    float* output_channels[] = {out_left.data(), out_right.data()};
    auto& input = plugin.inputs.buffers[plugin.inputs.main_index];
    auto& output = plugin.outputs.buffers[plugin.outputs.main_index];
    input.channelBuffers32 = input_channels;
    output.channelBuffers32 = output_channels;
    ProcessData data{};
    data.processMode = kOffline;
    data.symbolicSampleSize = kSample32;
    data.numSamples = block_frames;
    data.numInputs = static_cast<int32>(plugin.inputs.buffers.size());
    data.numOutputs = static_cast<int32>(plugin.outputs.buffers.size());
    data.inputs = plugin.inputs.buffers.data();
    data.outputs = plugin.outputs.buffers.data();
    OutputParameters parameter_output;
    data.outputParameterChanges = &parameter_output;
    std::vector<float> result(sample_count);
    for (int block = 0; block < warmup_blocks + signal_blocks; ++block) {
        const bool warmup = block < warmup_blocks;
        const auto start = 2 * block_frames * std::max(0, block - warmup_blocks);
        for (int frame = 0; frame < block_frames; ++frame) {
            left[frame] = warmup ? 0 : source[start + 2 * frame];
            right[frame] = warmup ? 0 : source[start + 2 * frame + 1];
        }
        out_left.fill(0);
        out_right.fill(0);
        input.silenceFlags = warmup ? 3 : 0;
        output.silenceFlags = 0;
        parameter_output.reset();
        need(plugin.processor->process(data) == kResultOk, "offline process refused");
        for (int frame = 0; frame < block_frames; ++frame) {
            need(std::isfinite(out_left[frame]) && std::isfinite(out_right[frame]), "nonfinite rendered output");
            if (!warmup) {
                result[start + 2 * frame] = out_left[frame];
                result[start + 2 * frame + 1] = out_right[frame];
            }
        }
    }
    return result;
}

unsigned number(std::string_view value) {
    unsigned result{};
    const auto parsed = std::from_chars(value.data(), value.data() + value.size(), result);
    need(parsed.ec == std::errc{} && parsed.ptr == value.data() + value.size(), "invalid processing count");
    return result;
}

int run(const std::vector<fs::path>& args) {
    need(args.size() >= 2, "usage: vst3-stereo inspect|capture|render ABSOLUTE-BUNDLE ...");
    const auto command = utf8(args[0]);
    need((command == "inspect" && args.size() == 2) || (command == "capture" && args.size() == 5)
         || (command == "render" && args.size() == 11), "unexpected VST3 host command or arguments");
    Plugin plugin;
    plugin.open(args[1]);
    if (command == "inspect") {
        const auto classes = plugin.audio_classes();
        need(plugin.close(), "native cleanup failed");
        std::cout << "{\"classes\":[";
        for (std::size_t i = 0; i < classes.size(); ++i) {
            if (i) std::cout << ',';
            std::cout << "{\"classId\":\"" << class_id(classes[i]) << "\",\"version\":";
            json_string(std::cout, text(classes[i].version));
            std::cout << '}';
        }
        std::cout << "]}\n";
        return 0;
    }
    auto selected = plugin.select(utf8(args[2]), utf8(args[3]));
    if (command == "capture") {
        plugin.configure(selected);
        tonepak::Stream state;
        need(plugin.component->getState(&state) == kResultOk && !state.overflow && !state.bytes().empty()
             && state.bytes().size() <= state_limit, "component state capture refused or exceeds bound");
        plugin.activate();
        const auto latency = plugin.processor->getLatencySamples();
        const auto tail = plugin.processor->getTailSamples();
        need(plugin.close(), "native cleanup failed");
        output_bytes(args[4], state.bytes().data(), state.bytes().size());
        std::cout << "{\"latencySamples\":" << latency << ",\"tailSamples\":" << tail
                  << ",\"stateSha256\":\"" << sha(state.bytes().data(), state.bytes().size()) << "\"}\n";
        return 0;
    }
    const auto state = input_bytes(args[4], state_limit);
    const auto stimulus = input_bytes(args[6], sample_count * sizeof(float));
    const auto state_hash = sha(state.data(), state.size()), input_hash = sha(stimulus.data(), stimulus.size());
    need(state_hash == utf8(args[5]) && input_hash == utf8(args[7]), "native input SHA-256 differs");
    need(stimulus.size() == sample_count * sizeof(float), "input frame count differs");
    std::vector<float> source(sample_count);
    std::memcpy(source.data(), stimulus.data(), stimulus.size());
    need(std::all_of(source.begin(), source.end(), [](float sample) { return std::isfinite(sample); }), "finite input required");
    plugin.configure(selected);
    tonepak::Stream stream(state);
    need(plugin.component->setState(&stream) == kResultOk, "component state restore refused");
    plugin.activate();
    const auto latency = plugin.processor->getLatencySamples(), tail = plugin.processor->getTailSamples();
    need(latency == number(utf8(args[9])) && tail == number(utf8(args[10])), "authored latency or tail differs");
    plugin.start();
    const auto result = process(plugin, source);
    need(plugin.close(), "native cleanup failed");
    const auto length = result.size() * sizeof(float);
    output_bytes(args[8], result.data(), length);
    std::cout << "{\"outcome\":\"passed\",\"protocol\":\"" << protocol << "\",\"classId\":\"" << class_id(selected)
              << "\",\"version\":";
    json_string(std::cout, text(selected.version));
    std::cout << ",\"stateRestored\":true,\"cleanupSucceeded\":true,\"deviceAccess\":false,\"editorCreated\":false"
              << ",\"auxiliaryBusesInactive\":true,\"eventBusesInactive\":true,\"allProcessedSamplesFinite\":true"
              << ",\"stateSha256\":\"" << state_hash << "\",\"inputSha256\":\"" << input_hash
              << "\",\"outputSha256\":\"" << sha(result.data(), length)
              << "\",\"postActivationLatencySamples\":" << latency << ",\"postActivationTailSamples\":" << tail
              << ",\"warmupBlocks\":" << warmup_blocks << ",\"signalBlocks\":" << signal_blocks
              << ",\"processCallsCompleted\":" << warmup_blocks + signal_blocks << "}\n";
    return 0;
}
} // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t** argv) {
#else
int main(int argc, char** argv) {
#endif
    try {
        return run({argv + 1, argv + argc});
    } catch (const std::exception& error) {
        std::cout << "{\"outcome\":\"failed\",\"error\":";
        json_string(std::cout, error.what());
        std::cout << "}\n";
        return 1;
    }
}
