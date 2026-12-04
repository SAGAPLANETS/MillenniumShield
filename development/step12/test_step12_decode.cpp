#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <winrt/base.h>

#include "snapshot.h"
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>

static std::string wide_to_utf8(const std::wstring& w) {
    if (w.empty()) return {};
    int needed = WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return {};
    std::string out(static_cast<size_t>(needed), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w.data(), static_cast<int>(w.size()), out.data(), needed, nullptr, nullptr);
    return out;
}

int main(int argc, char** argv) {
    SetConsoleOutputCP(CP_UTF8);
    winrt::init_apartment();

    if (argc < 3) {
        std::cerr << "Usage: test_step12_decode.exe <json_path> <expect_ok|expect_fail>\n";
        return 2;
    }
    const std::string path = argv[1];
    const std::string expect = argv[2];

    std::ifstream in(path, std::ios::binary);
    if (!in) {
        std::cerr << "FILE_OPEN_FAILED: " << path << "\n";
        return 2;
    }
    std::ostringstream ss;
    ss << in.rdbuf();
    const std::string body = ss.str();

    const auto now = step12::utc_filetime();
    const auto res = step12::decode(body, now, step12::Mode::LiveRest);
    if (expect == "expect_ok") {
        if (!res) {
            std::cerr << "UNEXPECTED_DECODE_FAIL: " << wide_to_utf8(res.error) << "\n";
            return 1;
        }
        std::cout << "DECODE_OK\n";
        for (size_t i = 0; i < res.snapshot.panels.size(); ++i) {
            std::cout << "--- PANEL " << i << " ---\n" << wide_to_utf8(res.snapshot.panels[i]);
        }
        return 0;
    }
    if (expect == "expect_fail") {
        if (res) {
            std::cerr << "UNEXPECTED_DECODE_OK\n";
            return 1;
        }
        std::cout << "DECODE_FAIL_EXPECTED: " << wide_to_utf8(res.error) << "\n";
        return 0;
    }
    std::cerr << "UNKNOWN_EXPECTATION: " << expect << "\n";
    return 2;
}
