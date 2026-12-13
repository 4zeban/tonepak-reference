#pragma once

#include <pluginterfaces/base/ibstream.h>
#include <pluginterfaces/vst/ivsthostapplication.h>
#include <algorithm>
#include <cstdint>
#include <cstring>
#include <stdexcept>
#include <vector>

namespace tonepak {
using namespace Steinberg;
using namespace Steinberg::Vst;

constexpr std::size_t capture_cap = 16U * 1024U * 1024U;
inline void need(bool ok, const char* message) { if (!ok) throw std::runtime_error(message); }
inline bool same(const TUID a, const TUID b) { return std::memcmp(a, b, sizeof(TUID)) == 0; }
class Host final : public IHostApplication {
    uint32 refs{1};
public:
    tresult PLUGIN_API queryInterface(const TUID id, void** out) override {
        if (!out) return kInvalidArgument;
        *out = nullptr;
        if (!same(id, INLINE_UID_OF(FUnknown)) && !same(id, INLINE_UID_OF(IHostApplication))) return kNoInterface;
        *out = this; addRef(); return kResultOk;
    }
    uint32 PLUGIN_API addRef() override { return ++refs; }
    uint32 PLUGIN_API release() override { return refs ? --refs : 0; }
    tresult PLUGIN_API getName(String128 name) override {
        std::fill_n(name, 128, TChar{});
        constexpr char label[] = "Tonepak offline state host";
        for (std::size_t i = 0; i < sizeof(label); ++i) name[i] = label[i];
        return kResultOk;
    }
    tresult PLUGIN_API createInstance(TUID, TUID, void** out) override {
        if (out) *out = nullptr;
        return kNoInterface;
    }
};
class Stream final : public IBStream {
    uint32 refs{1};
    std::vector<std::uint8_t> data;
    std::size_t position{};
public:
    Stream() = default;
    explicit Stream(const std::vector<std::uint8_t>& bytes) : data(bytes) {}
    bool overflow{};
    std::uint64_t requested_extent{};
    const auto& bytes() const { return data; }
    tresult PLUGIN_API queryInterface(const TUID id, void** out) override {
        if (!out) return kInvalidArgument;
        *out = nullptr;
        if (!same(id, INLINE_UID_OF(FUnknown)) && !same(id, INLINE_UID_OF(IBStream))) return kNoInterface;
        *out = this; addRef(); return kResultOk;
    }
    uint32 PLUGIN_API addRef() override { return ++refs; }
    uint32 PLUGIN_API release() override { return refs ? --refs : 0; }
    tresult PLUGIN_API read(void* destination, int32 count, int32* read_count) override {
        if (read_count) *read_count = 0;
        if (count < 0 || (count && !destination)) return kInvalidArgument;
        const auto available = position < data.size() ? data.size() - position : 0U;
        const auto n = std::min(static_cast<std::size_t>(count), available);
        if (n) std::memcpy(destination, data.data() + position, n);
        position += n;
        if (read_count) *read_count = static_cast<int32>(n);
        return kResultOk;
    }
    tresult PLUGIN_API write(void* source, int32 count, int32* written) override {
        if (written) *written = 0;
        if (count < 0 || (count && !source)) return kInvalidArgument;
        const auto end = std::uint64_t(position) + static_cast<std::uint32_t>(count);
        requested_extent = std::max(requested_extent, end);
        if (end > capture_cap) { overflow = true; return kInvalidArgument; }
        if (end > data.size()) data.resize(static_cast<std::size_t>(end));
        if (count) std::memcpy(data.data() + position, source, static_cast<std::size_t>(count));
        position = static_cast<std::size_t>(end);
        if (written) *written = count;
        return kResultOk;
    }
    tresult PLUGIN_API seek(int64 offset, int32 mode, int64* result) override {
        if (mode < kIBSeekSet || mode > kIBSeekEnd) return kInvalidArgument;
        const auto base = mode == kIBSeekSet ? int64{} : mode == kIBSeekCur ? int64(position) : int64(data.size());
        if (offset < -base || offset > int64(capture_cap) - base) { overflow = true; return kInvalidArgument; }
        position = static_cast<std::size_t>(base + offset);
        if (result) *result = int64(position);
        return kResultOk;
    }
    tresult PLUGIN_API tell(int64* result) override {
        if (!result) return kInvalidArgument;
        *result = int64(position); return kResultOk;
    }
};
} // namespace tonepak
