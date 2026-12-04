#pragma once
#include <array>
#include <stop_token>
#include <string>

namespace step12 {
enum class Mode { Synthetic, SealedRest, LiveRest };
struct Options {
    std::wstring repo, python, state;
    Mode mode{Mode::Synthetic};
};

struct Snapshot {
    std::array<std::wstring,4> panels;
    std::wstring evidence_hash;
    bool completed{};
};

struct ReadResult {
    Snapshot snapshot;
    std::wstring error;
    explicit operator bool() const { return error.empty(); }
};

bool local_path(const std::wstring& path);
ReadResult decode(const std::string& body, unsigned long long now_filetime,Mode mode=Mode::Synthetic);
ReadResult read_snapshot(const Options& options, std::stop_token stop={});
unsigned long long utc_filetime();
}
