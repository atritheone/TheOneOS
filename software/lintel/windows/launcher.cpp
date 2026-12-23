// Lintel's Windows entry point. Forward argv and the original three handles to
// WSL directly. Neither cmd.exe nor a POSIX command interpreter sees user text.
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <algorithm>
#include <cwctype>
#include <iostream>
#include <set>
#include <string>
#include <vector>

using std::wstring;

#ifndef LINTEL_DISTRO
#define LINTEL_DISTRO L"Lintel"
#endif

static wstring quote(const wstring& arg) {
    if (!arg.empty() && arg.find_first_of(L" \t\n\r\"") == wstring::npos) return arg;
    wstring out = L"\"";
    size_t slashes = 0;
    for (const auto c : arg) {
        if (c == L'\\') { ++slashes; continue; }
        out.append(c == L'"' ? 2 * slashes + 1 : slashes, L'\\');
        out += c;
        slashes = 0;
    }
    out.append(2 * slashes, L'\\');
    return out + L'"';
}

static void error(const wchar_t* message) {
    std::wcerr << L"lintel: " << message << L'\n';
}

static bool normal(const wstring& path, bool directory) {
    DWORD attrs = GetFileAttributesW(path.c_str());
    return attrs != INVALID_FILE_ATTRIBUTES && !(attrs & FILE_ATTRIBUTE_REPARSE_POINT)
        && bool(attrs & FILE_ATTRIBUTE_DIRECTORY) == directory;
}

static bool t1os(const wstring& root, const wstring& label) {
    if (_wcsnicmp(label.c_str(), L"T1OS", 4)) return false;
    for (const auto path : {L"the one", L"the one\\settings", L"master", L"software"})
        if (!normal(root + path, true)) return false;
    const auto marker = root + L"the one\\settings\\hardware-root.marker";
    if (!normal(marker, false)) return false;
    HANDLE file = CreateFileW(marker.c_str(), GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
        FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    char data[65] = {};
    DWORD size = 0;
    const bool ok = ReadFile(file, data, 64, &size, nullptr) != 0;
    CloseHandle(file);
    if (!ok) return false;
    std::string value(data, size);
    while (!value.empty() && (value.back() == '\n' || value.back() == '\r')) value.pop_back();
    return value == "T1OS hardware root filesystem";
}

// An NTFS volume can be writable while its OS tree is ACL-protected.
// Opening a directory for FILE_ADD_FILE checks rights without creating a file.
static bool writable(const wstring& path) {
    HANDLE h = CreateFileW(path.c_str(), FILE_ADD_FILE | FILE_ADD_SUBDIRECTORY,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
        FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    CloseHandle(h);
    return true;
}

struct Drive {
    wchar_t letter;
    wstring id, label, filesystem;
    bool usb, removable, readonly;
};

static std::vector<Drive> drives(wchar_t system) {
    DWORD mask = GetLogicalDrives();
    std::vector<Drive> result;
    std::set<wstring> seen;
    for (int i = -1; i < 26; ++i) {
        const wchar_t letter = i < 0 ? system : static_cast<wchar_t>('A' + i);
        if (i >= 0 && (letter == system || !(mask & (1u << i)))) continue;
        const auto root = wstring(1, letter) + L":\\";
        const UINT type = GetDriveTypeW(root.c_str());
        if (type != DRIVE_FIXED && type != DRIVE_REMOVABLE && type != DRIVE_CDROM) continue;
        wchar_t label[261] = {}, fs[64] = {}, volume[128] = {};
        DWORD flags = 0;
        if (!GetVolumeInformationW(root.c_str(), label, 261, nullptr, nullptr, &flags, fs, 64)
            || !GetVolumeNameForVolumeMountPointW(root.c_str(), volume, 128)) continue;
        wstring id(volume);
        auto pos = id.find(L'{');
        if (pos == wstring::npos || id.size() != pos + 39) continue;
        id = id.substr(pos + 1, 36);
        if (!seen.insert(id).second) continue;
        result.push_back({letter, id, label, fs, letter != system && t1os(root, label),
            type == DRIVE_REMOVABLE, (flags & FILE_READ_ONLY_VOLUME) != 0});
    }
    return result;
}

static BOOL WINAPI handle(DWORD type) {
    // wsl.exe owns console signals. Wait for its final status.
    return type == CTRL_C_EVENT || type == CTRL_BREAK_EVENT;
}

int wmain(int argc, wchar_t** argv) {
    SetErrorMode(SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX);
    wchar_t dir[MAX_PATH] = {};
    if (!GetSystemDirectoryW(dir, MAX_PATH) || dir[1] != L':') return 125;
    const wstring wsl = wstring(dir) + L"\\wsl.exe";
    const wchar_t windows = static_cast<wchar_t>(towupper(dir[0]));
    std::vector<wstring> args{wsl, L"--distribution", LINTEL_DISTRO,
        L"--user", L"root", L"--cd", L"/", L"--exec", L"/bin/lintel"};
    if (argc == 2 && wstring(argv[1]) == L"--shutdown") {
        args = {wsl, L"--terminate", LINTEL_DISTRO};
    } else {
        auto volumes = drives(windows);
        if (volumes.empty() || volumes[0].letter != windows) {
            error(L"The Windows system volume is unavailable.");
            return 125;
        }
        wchar_t target = 0;
        int index = 1;
        if (argc > 1 && wstring(argv[1]) == L"--local") {
            index++;
        } else {
            bool required = argc > 1 && wstring(argv[1]) == L"--usb";
            if (required) index++;
            wchar_t requested = 0;
            if (required && argc > index && wcslen(argv[index]) == 2 && argv[index][1] == L':')
                requested = static_cast<wchar_t>(towupper(argv[index++][0]));
            for (const auto& drive : volumes) {
                if (!drive.usb || (requested && drive.letter != requested)) continue;
                if (target) {
                    error(L"Multiple drives contain The One OS. Choose --usb D: or --local.");
                    return 125;
                }
                target = drive.letter;
            }
            if (required && !target) {
                error(L"No matching USB drive containing The One OS. Reconnect it or choose --local.");
                return 125;
            }
        }
        args.push_back(L"--volumes");
        for (const auto& d : volumes) {
            if (d.usb && d.letter != target) continue; // never alias a second OS root
            wstring entry(1, d.letter);
            entry += d.letter == windows ? L'W' : d.letter == target ? L'T' : L'D';
            entry += d.removable ? L'R' : L'F';
            const bool layer = d.letter == target && (d.readonly
                || !writable(wstring(1, d.letter) + L":\\master"));
            entry += layer ? L'O' : d.readonly ? L'R' : L'W';
            args.push_back(entry + d.id);
            args.push_back(d.label);
            args.push_back(d.filesystem);
        }
        // Keep the Windows caller's path for --here, and for commands run
        // from a shell or an agent. An interactive profile starts at 1/.
        std::vector<wchar_t> cwd(32768);
        const auto n = GetCurrentDirectoryW(static_cast<DWORD>(cwd.size()), cwd.data());
        args.push_back(L"--");
        args.emplace_back(n && n < cwd.size() ? cwd.data() : L"");
        for (; index < argc; ++index) args.emplace_back(argv[index]);
    }

    wstring line;
    for (const auto& s : args) {
        if (!line.empty()) line += L' ';
        line += quote(s);
    }
    if (line.size() >= 32767) {
        error(L"Command too long. Use stdin or a JSON Lines session.");
        return 125;
    }
    SetEnvironmentVariableW(L"WSLENV", nullptr);
    SetEnvironmentVariableW(L"WSL_UTF8", L"1");
    SetConsoleCtrlHandler(handle, TRUE);
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(wsl.c_str(), line.data(), nullptr, nullptr, TRUE, 0, nullptr, dir, &si, &pi)) {
        error(L"WSL 2 could not be started. Check wsl.exe --status.");
        return 125;
    }
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD status = 125;
    GetExitCodeProcess(pi.hProcess, &status);
    CloseHandle(pi.hProcess);
    return static_cast<int>(status);
}
