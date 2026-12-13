// Offline VST3 state host. Rendering requires the supplied component state
// and runs without opening a plug-in editor or audio device.
#import <Foundation/Foundation.h>
#include "vst3_host_primitives.hpp"
#include <CommonCrypto/CommonDigest.h>
#include <CoreFoundation/CoreFoundation.h>
#include <pluginterfaces/base/ibstream.h>
#include <pluginterfaces/gui/iplugview.h>
#include <pluginterfaces/vst/ivstparameterchanges.h>
#include <pluginterfaces/base/ipluginbase.h>
#include <pluginterfaces/vst/ivstaudioprocessor.h>
#include <pluginterfaces/vst/ivstcomponent.h>
#include <pluginterfaces/vst/ivsteditcontroller.h>
#include <pluginterfaces/vst/ivsthostapplication.h>
#include <pluginterfaces/vst/ivstmessage.h>
#include <pluginterfaces/vst/ivstunits.h>
#include <pluginterfaces/vst/vstspeaker.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <memory>
#include <filesystem>
#include <cstdio>
#include <cstring>
#include <stdexcept>
#include <vector>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

using namespace Steinberg;
using namespace Steinberg::Vst;
namespace {
using tonepak::need;
using tonepak::same;
using tonepak::Host;
using tonepak::Stream;
NSString* text(const char* value, std::size_t bound) {
    const auto n = strnlen(value, bound);
    need(n < bound, "unterminated plugin metadata");
    auto* result = [[NSString alloc] initWithBytes:value length:n encoding:NSUTF8StringEncoding];
    need(result != nil, "invalid plugin metadata UTF8");
    return result;
}
NSString* cid(const TUID value) {
    char result[33]{};
    constexpr char hex[] = "0123456789ABCDEF";
    for (unsigned i = 0; i < 16; ++i) {
        const auto b = static_cast<unsigned char>(value[i]);
        result[2*i] = hex[b >> 4]; result[2*i+1] = hex[b & 15];
    }
    return @(result);
}
struct Probe {
    Host host;
    CFBundleRef bundle{};
    IPluginFactory* factory{};
    IPluginFactory2* factory2{};
    IComponent* component{};
    IEditController* controller{};
    IAudioProcessor* processor{};
    IConnectionPoint* component_connection{};
    IConnectionPoint* controller_connection{};
    bool entered{}, component_initialized{}, controller_initialized{}, component_connected{}, controller_connected{};
    bool active{}, processing{}, audio_input{}, audio_output{};
    bool (*exit)(){};
    const char* phase{"module_load"};
    bool close() noexcept {
        bool ok = true;
        if (processing) { ok = processor->setProcessing(false) == kResultOk && ok; processing = false; }
        if (active) { ok = component->setActive(false) == kResultOk && ok; active = false; }
        if (audio_output) { ok = component->activateBus(kAudio, kOutput, 0, false) == kResultOk && ok; audio_output = false; }
        if (audio_input) { ok = component->activateBus(kAudio, kInput, 0, false) == kResultOk && ok; audio_input = false; }
        if (controller_connected) { ok = controller_connection->disconnect(component_connection) == kResultOk && ok; controller_connected = false; }
        if (component_connected) { ok = component_connection->disconnect(controller_connection) == kResultOk && ok; component_connected = false; }
        if (controller_connection) { controller_connection->release(); controller_connection = nullptr; }
        if (component_connection) { component_connection->release(); component_connection = nullptr; }
        if (processor) { processor->release(); processor = nullptr; }
        if (controller_initialized) { ok = controller->terminate() == kResultOk && ok; controller_initialized = false; }
        if (controller) { controller->release(); controller = nullptr; }
        if (component_initialized) { ok = component->terminate() == kResultOk && ok; component_initialized = false; }
        if (component) { component->release(); component = nullptr; }
        if (factory2) { factory2->release(); factory2 = nullptr; }
        if (factory) { factory->release(); factory = nullptr; }
        if (entered) { ok = exit && exit() && ok; entered = false; }
        if (bundle) { CFBundleUnloadExecutable(bundle); CFRelease(bundle); bundle = nullptr; }
        return ok;
    }
    ~Probe() { close(); }
    void open(const char* path, NSMutableDictionary* facts, bool record_controller_identity = false, NSString* expected_class = nil, NSString* expected_version = nil) {
        auto url = CFURLCreateFromFileSystemRepresentation(nullptr, reinterpret_cast<const UInt8*>(path), std::strlen(path), true);
        need(url, "bundle URL"); bundle = CFBundleCreate(nullptr, url); CFRelease(url);
        need(bundle && CFBundleLoadExecutable(bundle), "native bundle load");
        auto entry = reinterpret_cast<bool(*)(CFBundleRef)>(CFBundleGetFunctionPointerForName(bundle, CFSTR("bundleEntry")));
        exit = reinterpret_cast<bool(*)()>(CFBundleGetFunctionPointerForName(bundle, CFSTR("bundleExit")));
        auto get = reinterpret_cast<IPluginFactory*(*)()>(CFBundleGetFunctionPointerForName(bundle, CFSTR("GetPluginFactory")));
        need(entry && exit && get, "native bundle exports"); entered = entry(bundle); need(entered, "bundleEntry");
        factory = get(); need(factory, "native factory");
        need(factory->queryInterface(INLINE_UID_OF(IPluginFactory2), reinterpret_cast<void**>(&factory2)) == kResultOk && factory2, "versioned factory");
        const auto count = factory->countClasses(); need(count > 0 && count <= 256, "bounded native class count");
        PClassInfo2 selected{}; unsigned matches{};
        for (int32 i = 0; i < count; ++i) { PClassInfo2 info{}; need(factory2->getClassInfo2(i, &info) == kResultOk, "class metadata");
            if (text(info.category, sizeof(info.category)) && std::strcmp(info.category, "Audio Module Class") == 0 && (!expected_class || [cid(info.cid) isEqual:expected_class])) { selected = info; ++matches; } }
        need(matches == 1, "one unambiguous native audio class required");
        facts[@"classId"] = cid(selected.cid); facts[@"version"] = text(selected.version, sizeof(selected.version)); facts[@"name"] = text(selected.name, sizeof(selected.name));
        need(!expected_version || [facts[@"version"] isEqual:expected_version], "exact class version differs");
        phase = "initialization";
        need(factory->createInstance(selected.cid, INLINE_UID_OF(IComponent), reinterpret_cast<void**>(&component)) == kResultOk && component, "component creation");
        need(component->initialize(&host) == kResultOk, "component initialization"); component_initialized = true;
        need(component->queryInterface(INLINE_UID_OF(IAudioProcessor), reinterpret_cast<void**>(&processor)) == kResultOk && processor, "audio processor interface");
        if (component->queryInterface(INLINE_UID_OF(IEditController), reinterpret_cast<void**>(&controller)) != kResultOk) {
            TUID id{}; need(component->getControllerClassId(id) == kResultOk, "controller class identity");
            need(factory->createInstance(id, INLINE_UID_OF(IEditController), reinterpret_cast<void**>(&controller)) == kResultOk && controller, "controller creation");
            need(controller->initialize(&host) == kResultOk, "controller initialization"); controller_initialized = true;
        }
        need(controller, "controller interface");
        component->queryInterface(INLINE_UID_OF(IConnectionPoint), reinterpret_cast<void**>(&component_connection));
        controller->queryInterface(INLINE_UID_OF(IConnectionPoint), reinterpret_cast<void**>(&controller_connection));
        if (component_connection && controller_connection) {
            need(component_connection->connect(controller_connection) == kResultOk, "component connection"); component_connected = true;
            need(controller_connection->connect(component_connection) == kResultOk, "controller connection"); controller_connected = true;
        }
        phase = "capabilities";
        NSMutableArray* buses = [NSMutableArray array];
        for (const auto media : {kAudio, kEvent}) for (const auto direction : {kInput, kOutput}) {
            const auto n = component->getBusCount(media, direction); need(n >= 0 && n <= 64, "bounded bus count");
            for (int32 index = 0; index < n; ++index) { BusInfo info{}; need(component->getBusInfo(media, direction, index, info) == kResultOk, "bus metadata");
                NSMutableDictionary* row = [@{@"media":@(media), @"direction":@(direction), @"index":@(index), @"channels":@(info.channelCount), @"flags":@(info.flags)} mutableCopy];
                if (media == kAudio) { SpeakerArrangement arrangement{}; const auto code = processor->getBusArrangement(direction, index, arrangement);
                    row[@"arrangementResult"] = @(code); row[@"arrangement"] = [NSString stringWithFormat:@"%016llX", static_cast<unsigned long long>(arrangement)]; }
                [buses addObject:row];
            }
        }
        facts[@"buses"] = buses; facts[@"parameterCount"] = @(controller->getParameterCount());
        facts[@"float32SupportResult"] = @(processor->canProcessSampleSize(kSample32)); facts[@"float64SupportResult"] = @(processor->canProcessSampleSize(kSample64));
        facts[@"initializedLatencySamples"] = @(processor->getLatencySamples()); facts[@"initializedTailSamples"] = @(processor->getTailSamples());
        IUnitInfo* units{}; IProgramListData* programs{};
        const auto unit_result = controller->queryInterface(INLINE_UID_OF(IUnitInfo), reinterpret_cast<void**>(&units));
        const auto program_result = component->queryInterface(INLINE_UID_OF(IProgramListData), reinterpret_cast<void**>(&programs));
        facts[@"unitInfoResult"] = @(unit_result); facts[@"programListDataResult"] = @(program_result);
        if (units) { facts[@"unitCount"] = @(units->getUnitCount()); facts[@"programListCount"] = @(units->getProgramListCount()); units->release(); }
        if (programs) programs->release();
        if (record_controller_identity) {
            TUID controller_id{};
            const auto result = component->getControllerClassId(controller_id);
            facts[@"controllerClassIdQueryResult"] = @(result);
            facts[@"controllerKind"] = controller_initialized ? @"separate-controller" : @"combined-component-controller";
            facts[@"componentImplementsEditController"] = @(!controller_initialized);
            if (result == kResultOk) facts[@"controllerClassId"] = cid(controller_id);
            facts[@"engineControllerPolicyApplied"] = @NO;
        }
    }
    void prepare_editor_processing(NSMutableDictionary* facts) {
        phase = "editor_offline_setup";
        need(component->getBusCount(kAudio, kInput) == 1 && component->getBusCount(kAudio, kOutput) == 1,
             "editor diagnostic requires one stereo audio bus pair");
        need(processor->canProcessSampleSize(kSample32) == kResultOk, "Float32 refused");
        SpeakerArrangement input = SpeakerArr::kStereo, output = SpeakerArr::kStereo;
        const auto arrangement = processor->setBusArrangements(&input, 1, &output, 1);
        facts[@"requestedBusArrangementResult"] = @(arrangement); need(arrangement == kResultOk, "stereo request refused");
        ProcessSetup setup{}; setup.processMode = kOffline; setup.symbolicSampleSize = kSample32;
        setup.maxSamplesPerBlock = 128; setup.sampleRate = 48000;
        const auto result = processor->setupProcessing(setup);
        facts[@"setupProcessingResult"] = @(result); need(result == kResultOk, "offline setup refused");
        facts[@"postSetupLatencySamples"] = @(processor->getLatencySamples());
        facts[@"postSetupTailSamples"] = @(processor->getTailSamples());
    }
    void activate_editor_processing(NSMutableDictionary* facts, bool zero_profile=false) {
        phase = "editor_event_deactivation";
        const auto inputs = component->getBusCount(kEvent, kInput), outputs = component->getBusCount(kEvent, kOutput);
        facts[@"eventInputBusCount"] = @(inputs); facts[@"eventOutputBusCount"] = @(outputs);
        need(inputs == (zero_profile?0:1) && outputs == 0, "unexpected event bus topology");
        if(!zero_profile){
            BusInfo info{}; const auto metadata = component->getBusInfo(kEvent, kInput, 0, info);
            facts[@"eventInputBusInfoResult"] = @(metadata); need(metadata == kResultOk, "event metadata refused");
            facts[@"eventInputBusMetadata"] = @{@"channels":@(info.channelCount), @"flags":@(info.flags),
                @"busType":@(info.busType), @"media":@(info.mediaType), @"direction":@(info.direction), @"index":@0};
            const auto disabled = component->activateBus(kEvent, kInput, 0, false);
            facts[@"eventInputDeactivationResult"] = @(disabled); need(disabled == kResultOk, "event deactivation refused");
        }
        phase = "editor_component_activation";
        need(component->activateBus(kAudio, kInput, 0, true) == kResultOk, "audio input activation refused"); audio_input = true;
        need(component->activateBus(kAudio, kOutput, 0, true) == kResultOk, "audio output activation refused"); audio_output = true;
        need(component->setActive(true) == kResultOk, "component activation refused"); active = true;
        facts[@"postActivationLatencySamples"] = @(processor->getLatencySamples());
        facts[@"postActivationTailSamples"] = @(processor->getTailSamples());
        need(processor->getLatencySamples() == (zero_profile?0:7) && processor->getTailSamples() == 0, "declared latency / zero-tail premise changed");
        need(processor->setProcessing(true) == kResultOk, "processing activation refused"); processing = true;
        facts[@"processingReset"] = @"new instance; first setActive(true), first setProcessing(true), zero prior process calls";
    }

};
}

namespace {
constexpr int block_frames=128, warmup_blocks=32, signal_blocks=128;
struct OneParameter final : IParameterChanges, IParamValueQueue {
    uint32 refs{1};ParamID id{};ParamValue value{};unsigned point_reads{};
    tresult PLUGIN_API queryInterface(const TUID uid,void** out) override {
        if(!out)return kInvalidArgument;*out=nullptr;
        if(same(uid,INLINE_UID_OF(FUnknown)) || same(uid,INLINE_UID_OF(IParameterChanges))) *out=static_cast<IParameterChanges*>(this);
        else if(same(uid,INLINE_UID_OF(IParamValueQueue))) *out=static_cast<IParamValueQueue*>(this);
        else return kNoInterface;addRef();return kResultOk;
    }
    uint32 PLUGIN_API addRef() override{return ++refs;}
    uint32 PLUGIN_API release() override{return refs?--refs:0;}
    int32 PLUGIN_API getParameterCount() override{return 1;}
    IParamValueQueue* PLUGIN_API getParameterData(int32 index) override{return index==0?this:nullptr;}
    IParamValueQueue* PLUGIN_API addParameterData(const ParamID&,int32&) override{return nullptr;}
    ParamID PLUGIN_API getParameterId() override{return id;}
    int32 PLUGIN_API getPointCount() override{return 1;}
    tresult PLUGIN_API getPoint(int32 index,int32& offset,ParamValue& output) override{
        if(index!=0)return kInvalidArgument;offset=0;output=value;++point_reads;return kResultOk;
    }
    tresult PLUGIN_API addPoint(int32,ParamValue,int32&) override{return kNotImplemented;}
};
std::vector<float> render(Probe& probe, const std::vector<float>& input, IParameterChanges* edits, NSMutableDictionary* facts) {
    std::array<float, block_frames> left{}, right{}, out_left{}, out_right{};
    float* inputs[]{left.data(), right.data()}; float* outputs[]{out_left.data(), out_right.data()};
    AudioBusBuffers in{}, out{}; in.numChannels = out.numChannels = 2; in.channelBuffers32 = inputs; out.channelBuffers32 = outputs;
    ProcessData data{}; data.processMode = kOffline; data.symbolicSampleSize = kSample32; data.numSamples = block_frames;
    data.numInputs = data.numOutputs = 1; data.inputs = &in; data.outputs = &out;
    std::vector<float> result(input.size());
    facts[@"processCallsCompleted"] = @0; facts[@"allProcessedSamplesFinite"] = @YES;
    for (int block = 0; block < warmup_blocks + signal_blocks; ++block) {
        const bool warmup = block < warmup_blocks;
        for (int frame = 0; frame < block_frames; ++frame) {
            const auto index = std::size_t(std::max(0, block-warmup_blocks)*block_frames + frame)*2;
            left[frame] = warmup ? 0 : input[index]; right[frame] = warmup ? 0 : input[index+1];
        }
        std::fill(out_left.begin(), out_left.end(), 0.0f); std::fill(out_right.begin(), out_right.end(), 0.0f);
        in.silenceFlags = warmup ? 3 : 0; out.silenceFlags = 0;
        data.inputParameterChanges = block == 0 ? edits : nullptr;
        probe.phase = warmup ? "silence_warmup" : "finite_signal_render";
        const auto code = probe.processor->process(data);
        facts[@"lastProcessResult"] = @(code); need(code == kResultOk, "offline process refused");
        facts[@"processCallsCompleted"] = @(block+1);
        for (int frame = 0; frame < block_frames; ++frame) {
            if (!std::isfinite(out_left[frame]) || !std::isfinite(out_right[frame])) {
                facts[@"allProcessedSamplesFinite"] = @NO; need(false, "nonfinite rendered output");
            }
            if (!warmup) { const auto index = std::size_t((block-warmup_blocks)*block_frames+frame)*2;
                result[index] = out_left[frame]; result[index+1] = out_right[frame]; }
        }
    }
    facts[@"warmupBlocks"] = @(warmup_blocks); facts[@"signalBlocks"] = @(signal_blocks);
    return result;
}
NSString* sha(const void* data, std::size_t count) {
    unsigned char bytes[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(data, static_cast<CC_LONG>(count), bytes);
    NSMutableString* result=[NSMutableString string];
    for(auto byte:bytes)[result appendFormat:@"%02x",byte];
    return result;
}
std::vector<std::uint8_t> verified(NSString* path, NSUInteger length, NSString* expected) {
    need([path isKindOfClass:NSString.class] && path.isAbsolutePath && length>0 && length<=1024*1024,"bounded absolute file input required");
    int fd=::open(path.fileSystemRepresentation,O_RDONLY|O_NOFOLLOW|O_NONBLOCK);
    need(fd>=0,"verified input open");
    struct Guard {int fd;~Guard(){::close(fd);}} guard{fd};
    struct stat info{};need(::fstat(fd,&info)==0 && S_ISREG(info.st_mode) && info.st_size==static_cast<off_t>(length),"verified input length/type");
    std::vector<std::uint8_t> bytes(length);std::size_t count=0;
    while(count<length){auto n=::read(fd,bytes.data()+count,length-count);need(n>0,"verified input read");count+=n;}
    std::uint8_t extra;need(::read(fd,&extra,1)==0,"verified input extent");
    need([sha(bytes.data(),bytes.size()) isEqual:expected],"verified input SHA256 mismatch");
    return bytes;
}
void exclusive_write(NSString* path,const std::vector<float>& samples) {
    need([path isKindOfClass:NSString.class] && path.isAbsolutePath,"absolute output required");
    int fd=::open(path.fileSystemRepresentation,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);need(fd>=0,"exclusive output create");
    struct Guard {int fd;~Guard(){::close(fd);}} guard{fd};
    auto* bytes=reinterpret_cast<const std::uint8_t*>(samples.data());std::size_t count=0,length=samples.size()*sizeof(float);
    while(count<length){auto n=::write(fd,bytes+count,length-count);need(n>0,"output write");count+=n;}
}
}
int capture_zero(const char* filename) {
    Probe probe;auto* facts=[NSMutableDictionary dictionary];int status=0;
    try {
        auto* data=[NSData dataWithContentsOfFile:@(filename)];need(data && data.length<=16384,"bounded capture plan");
        NSDictionary* plan=[NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
        need([plan isKindOfClass:NSDictionary.class] && [plan[@"protocol"] isEqual:@"tonepak-vst3-capture-zero-1"],"capture protocol");
        NSString* bundle=plan[@"bundle"],* output=plan[@"outputState"],* expected=plan[@"classId"],* version=plan[@"version"];
        need([bundle isKindOfClass:NSString.class] && bundle.isAbsolutePath && [output isKindOfClass:NSString.class] && output.isAbsolutePath && [expected isKindOfClass:NSString.class] && expected.length==32 && [version isKindOfClass:NSString.class] && version.length>0,"capture identity and paths");
        probe.open(bundle.fileSystemRepresentation,facts,true,expected,version);probe.prepare_editor_processing(facts);
        need(probe.component->getBusCount(kEvent,kInput)==0 && probe.component->getBusCount(kEvent,kOutput)==0 && probe.processor->getLatencySamples()==0 && probe.processor->getTailSamples()==0,"capture zero-event/latency/tail profile differs");
        Stream state;const auto result=probe.component->getState(&state);need(result==kResultOk && !state.overflow && !state.bytes().empty() && state.bytes().size()<=65536,"component state capture refused or oversized");
        auto* rows=[NSMutableArray array];const auto count=probe.controller->getParameterCount();need(count>=0 && count<=4096,"bounded capture parameter metadata");
        for(int32 index=0;index<count;++index){ParameterInfo info{};need(probe.controller->getParameterInfo(index,info)==kResultOk,"capture parameter metadata refused");
            auto wide=[](const TChar* value){std::size_t n=0;while(n<128 && value[n])++n;need(n<128,"bounded parameter label");return [[NSString alloc] initWithCharacters:reinterpret_cast<const unichar*>(value) length:n];};
            [rows addObject:@{@"nativeId":@(info.id),@"title":wide(info.title),@"units":wide(info.units),@"flags":@(info.flags),@"stepCount":@(info.stepCount),@"currentNormalized":@(probe.controller->getParamNormalized(info.id)),@"plainAtZero":@(probe.controller->normalizedParamToPlain(info.id,0)),@"plainAtOne":@(probe.controller->normalizedParamToPlain(info.id,1))}];
        }
        facts[@"parameters"]=rows;facts[@"stateBytes"]=@(state.bytes().size());facts[@"stateSha256"]=sha(state.bytes().data(),state.bytes().size());
        need(probe.close(),"capture cleanup failed");facts[@"cleanupSucceeded"]=@YES;
        int fd=::open(output.fileSystemRepresentation,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW,0600);need(fd>=0,"exclusive state output create");
        std::size_t written=0;while(written<state.bytes().size()){auto n=::write(fd,state.bytes().data()+written,state.bytes().size()-written);if(n<=0){::close(fd);need(false,"state output write");}written+=n;}need(::close(fd)==0,"state output close");
        facts[@"protocol"]=@"tonepak-vst3-capture-zero-1";facts[@"outcome"]=@"passed";facts[@"processCallsCompleted"]=@0;facts[@"deviceAccess"]=@NO;facts[@"editorCreated"]=@NO;
    }catch(const std::exception& error){facts[@"outcome"]=@"failed";facts[@"error"]=@(error.what());facts[@"cleanupSucceeded"]=@(probe.close());status=1;}
    auto* data=[NSJSONSerialization dataWithJSONObject:facts options:NSJSONWritingSortedKeys error:nil];if(!data || data.length>1024*1024 || std::fwrite(data.bytes,1,data.length,stdout)!=data.length)return 1;return status;
}
int main(int argc,char** argv) {@autoreleasepool {
    if(argc==3 && std::strcmp(argv[1],"--capture-zero")==0)return capture_zero(argv[2]);
    Probe probe;auto* facts=[NSMutableDictionary dictionary];int status=0;
    try {
        const bool metadata=argc==3 && std::strcmp(argv[1],"--parameters")==0;
        need(argc==2 || metadata,"usage: tonepak-vst3-state [--parameters] trusted-plan.json");
        auto* planBytes=[NSData dataWithContentsOfFile:@(argv[metadata?2:1])];need(planBytes && planBytes.length<=16384,"bounded plan required");
        NSDictionary* plan=[NSJSONSerialization JSONObjectWithData:planBytes options:0 error:nil];
        need([plan isKindOfClass:NSDictionary.class],"plan object required");
        const bool zero_profile=[plan[@"protocol"] isEqual:@"tonepak-vst3-offline-state-zero-1"] || [plan[@"protocol"] isEqual:@"tonepak-vst3-offline-state-parameter-zero-1"];
        const bool parameters=[plan[@"protocol"] isEqual:@"tonepak-vst3-offline-state-parameter-1"] || [plan[@"protocol"] isEqual:@"tonepak-vst3-offline-state-parameter-zero-1"];
        need(parameters || zero_profile || [plan[@"protocol"] isEqual:@"tonepak-vst3-offline-state-1"],"plan protocol");
        need(parameters ? [plan[@"parameter"] isKindOfClass:NSDictionary.class] && !metadata : !plan[@"parameter"],"state-only and single-parameter protocols are distinct");
        need([plan[@"mode"] isEqual:@"restore"],"restore mode required");
        const auto state_length=[plan[@"stateBytes"] unsignedIntegerValue];need(state_length>0 && state_length<=65536,"component state bound");
        auto state=verified(plan[@"statePath"],state_length,plan[@"stateSha256"]);
        auto input_bytes=verified(plan[@"inputPath"],131072,plan[@"inputSha256"]);
        std::vector<float> input(input_bytes.size()/sizeof(float));std::memcpy(input.data(),input_bytes.data(),input_bytes.size());
        for(float value:input)need(std::isfinite(value),"finite input required");
        NSString* bundle=plan[@"bundle"],* expected_class=plan[@"classId"],* version=plan[@"version"];
        need([bundle isKindOfClass:NSString.class] && bundle.isAbsolutePath && [expected_class isKindOfClass:NSString.class] && expected_class.length==32 && [version isKindOfClass:NSString.class] && version.length>0,"bundle and exact class/version required");
        facts[@"protocol"]=plan[@"protocol"];facts[@"mode"]=plan[@"mode"];
        facts[@"stateSha256"]=sha(state.data(),state.size());facts[@"stateBytes"]=@(state.size());facts[@"inputSha256"]=sha(input.data(),input_bytes.size());
        facts[@"deviceAccess"]=@NO;facts[@"editorCreated"]=@NO;
        probe.open(bundle.fileSystemRepresentation,facts,true,expected_class,version);
        probe.prepare_editor_processing(facts);
        {
            Stream stream(state);
            const auto result = probe.component->setState(&stream);
            facts[@"componentSetStateResult"] = @(result);
            need(result == kResultOk, "component state restore refused");
            facts[@"stateRestored"] = @YES;
        }
        OneParameter parameter;
        if(parameters){
            NSDictionary* authored=plan[@"parameter"];
            need(authored.count==3 && [authored[@"domain"] isEqual:@"normalized-millionths"],"native parameter domain/shape unsupported");
            auto integer=[](id value){return [value isKindOfClass:NSNumber.class] && CFGetTypeID((__bridge CFTypeRef)value)!=CFBooleanGetTypeID() && [value doubleValue]==[value longLongValue];};
            need(integer(authored[@"nativeId"]) && [authored[@"nativeId"] longLongValue]>=0 && [authored[@"nativeId"] unsignedLongLongValue]<=UINT32_MAX,"native ParamID out of range");
            need(integer(authored[@"value"]) && [authored[@"value"] longLongValue]>=0 && [authored[@"value"] longLongValue]<=1000000,"normalized value out of range");
            parameter.id=[authored[@"nativeId"] unsignedIntValue];parameter.value=[authored[@"value"] doubleValue]/1000000.0;
            const auto count=probe.controller->getParameterCount();need(count>=0 && count<=4096,"bounded post-state parameter count");
            ParameterInfo selected{};unsigned matches=0;
            for(int32 index=0;index<count;++index){ParameterInfo info{};need(probe.controller->getParameterInfo(index,info)==kResultOk,"post-state parameter metadata refused");if(info.id==parameter.id){selected=info;++matches;}}
            need(matches==1,"native ParamID not found or ambiguous");
            need((selected.flags&ParameterInfo::kIsReadOnly)==0,"native parameter is read-only");
            need((selected.flags&ParameterInfo::kCanAutomate)!=0,"native parameter is not automatable");
            need(selected.stepCount>=0 && (selected.stepCount==0 || ([authored[@"value"] unsignedLongLongValue]*static_cast<unsigned long long>(selected.stepCount))%1000000==0),"normalized value is not a discrete parameter step");
            facts[@"parameter"]=@{@"nativeId":@(parameter.id),@"domain":@"normalized-millionths",@"value":authored[@"value"],@"normalizedValue":@(parameter.value),@"flags":@(selected.flags),@"stepCount":@(selected.stepCount)};
            facts[@"parameterOrdering"]=@"component-state-before-first-process-point";
        }
        if(metadata){
            const auto count=probe.controller->getParameterCount();need(count>=0 && count<=4096,"bounded parameter metadata");
            auto* rows=[NSMutableArray array];
            for(int32 index=0;index<count;++index){
                ParameterInfo info{};need(probe.controller->getParameterInfo(index,info)==kResultOk,"parameter metadata refused");
                auto wide=[](const TChar* value){std::size_t n=0;while(n<128 && value[n])++n;need(n<128,"bounded parameter label");return [[NSString alloc] initWithCharacters:reinterpret_cast<const unichar*>(value) length:n];};
                [rows addObject:@{@"nativeId":@(info.id),@"title":wide(info.title),@"units":wide(info.units),@"flags":@(info.flags),@"stepCount":@(info.stepCount),@"defaultNormalized":@(info.defaultNormalizedValue),@"plainAtZero":@(probe.controller->normalizedParamToPlain(info.id,0)),@"plainAtOne":@(probe.controller->normalizedParamToPlain(info.id,1))}];
            }
            facts[@"operation"]=@"post-state-parameter-metadata";facts[@"parameters"]=rows;
            facts[@"cleanupSucceeded"]=@(probe.close());need([facts[@"cleanupSucceeded"] boolValue],"native cleanup failed");
        }else{
            probe.activate_editor_processing(facts,zero_profile);
            auto output=render(probe,input,parameters?static_cast<IParameterChanges*>(&parameter):nullptr,facts);
            if(parameters){facts[@"parameterPointReads"]=@(parameter.point_reads);need(parameter.point_reads>0,"native parameter point was not consumed");}
            const bool clean=probe.close();facts[@"cleanupSucceeded"]=@(clean);need(clean,"native cleanup failed");
            exclusive_write(plan[@"outputPath"],output);facts[@"outputSha256"]=sha(output.data(),output.size()*sizeof(float));
            facts[@"outputFrames"]=@(output.size()/2);
        }
        facts[@"outcome"]=@"passed";
    }catch(const std::exception& error){facts[@"outcome"]=@"failed";facts[@"error"]=@(error.what());facts[@"cleanupSucceeded"]=@(probe.close());status=1;}
    auto* bytes=[NSJSONSerialization dataWithJSONObject:facts options:NSJSONWritingSortedKeys error:nil];
    if(!bytes || bytes.length>1024*1024 || std::fwrite(bytes.bytes,1,bytes.length,stdout)!=bytes.length)return 1;
    return status;
}}
