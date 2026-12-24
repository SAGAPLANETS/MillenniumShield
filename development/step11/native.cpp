#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <sddl.h>
#include <propkey.h>
#include <propvarutil.h>
#include <winrt/base.h>
#include <winrt/Windows.Data.Xml.Dom.h>
#include <winrt/Windows.UI.Notifications.h>

#include <cstdio>
#include <ctime>
#include <cstring>
#include <string>
#include <vector>

namespace {
constexpr wchar_t mutex_name[] = L"Global\\MillenniumShield.Step11.Guardian.v1";
constexpr wchar_t app_id[] = L"MillenniumShield.Step11.Guardian";
constexpr wchar_t window_class[] = L"MillenniumShieldStep11";
constexpr UINT tray_event = WM_APP+11;
constexpr UINT poll_timer = 11;
constexpr UINT exit_item = 1;
constexpr ULONGLONG minute_ms = 60000;
constexpr ULONGLONG heartbeat_timeout_ms = 3*minute_ms;
constexpr ULONGLONG retry_ms = 5000;
constexpr long long cycle_seconds = 15*60;
constexpr DWORD failure_exit = 73;

struct Guardian {
    HWND window{};
    HANDLE child{};
    HANDLE job{};
    HANDLE pipe{INVALID_HANDLE_VALUE};
    DWORD pid{};
    bool assigned{};
    bool terminating{};
    bool pipe_ready{};
    bool tray_ready{};
    bool feature_study{};
    ULONGLONG last_heartbeat{};
    ULONGLONG next_start{};
    ULONGLONG micro_at{};
    long long last_slot{};
    long long pending_slot{};
    UINT taskbar_created{};
    std::wstring repo, python, state, scenario{L"RANGE"}, log_path;
    std::string alert;
    std::string alert_key;
} g;

void log(const wchar_t* event, unsigned long long detail=0) {
    FILE* file = nullptr;
    if (g.log_path.empty() || _wfopen_s(&file,g.log_path.c_str(),L"a, ccs=UTF-8") || !file) return;
    SYSTEMTIME t{};
    GetSystemTime(&t);
    fwprintf(file,L"%04u-%02u-%02uT%02u:%02u:%02uZ %ls %llu\n",
             t.wYear,t.wMonth,t.wDay,t.wHour,t.wMinute,t.wSecond,event,detail);
    fclose(file);
}

std::wstring quote(const std::wstring& input) {
    std::wstring out=L"\"";
    size_t slashes=0;
    for (wchar_t c: input) {
        if (c==L'\\') {
            ++slashes;
            continue;
        }
        out.append(c==L'"'?2*slashes+1:slashes,L'\\');
        slashes=0;
        out+=c;
    }
    out.append(2*slashes,L'\\');
    return out+L'"';
}

std::wstring generation() {
    GUID id{};
    if (FAILED(CoCreateGuid(&id))) return {};
    wchar_t name[40]{};
    return StringFromGUID2(id,name,40)?std::wstring(name):std::wstring{};
}

PSECURITY_DESCRIPTOR pipe_descriptor() {
    HANDLE token{};
    if (!OpenProcessToken(GetCurrentProcess(),TOKEN_QUERY,&token)) return nullptr;
    DWORD size=0;
    GetTokenInformation(token,TokenUser,nullptr,0,&size);
    std::vector<unsigned char> storage(size);
    bool ok=size && GetTokenInformation(token,TokenUser,storage.data(),size,&size);
    CloseHandle(token);
    if (!ok) return nullptr;
    LPWSTR sid=nullptr;
    if (!ConvertSidToStringSidW(reinterpret_cast<TOKEN_USER*>(storage.data())->User.Sid,&sid)) return nullptr;
    std::wstring sddl=L"D:P(A;;GA;;;SY)(A;;GA;;;"+std::wstring(sid)+L")";
    LocalFree(sid);
    PSECURITY_DESCRIPTOR descriptor=nullptr;
    if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl.c_str(),SDDL_REVISION_1,&descriptor,nullptr))
        return nullptr;
    return descriptor;
}

void close_worker() {
    if (g.pipe!=INVALID_HANDLE_VALUE) {
        CloseHandle(g.pipe);
        g.pipe=INVALID_HANDLE_VALUE;
    }
    g.pipe_ready=false;
    if (g.job) CloseHandle(g.job);
    if (g.child) CloseHandle(g.child);
    g.job=nullptr;
    g.child=nullptr;
    g.pid=0;
    g.assigned=false;
    g.terminating=false;
}

bool launch(ULONGLONG now) {
    const auto id=generation();
    if (id.empty()) return false;
    auto descriptor=pipe_descriptor();
    if (!descriptor) return false;
    const std::wstring pipe_name=L"\\\\.\\pipe\\MillenniumShield.Step11."+id;
    SECURITY_ATTRIBUTES security{sizeof(security),descriptor,FALSE};
    g.pipe=CreateNamedPipeW(pipe_name.c_str(),PIPE_ACCESS_DUPLEX|FILE_FLAG_FIRST_PIPE_INSTANCE,
                            PIPE_TYPE_MESSAGE|PIPE_READMODE_MESSAGE|PIPE_NOWAIT|PIPE_REJECT_REMOTE_CLIENTS,
                            1,4096,4096,0,&security);
    LocalFree(descriptor);
    if (g.pipe==INVALID_HANDLE_VALUE) return false;
    g.job=CreateJobObjectW(nullptr,nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!g.job || !SetInformationJobObject(g.job,JobObjectExtendedLimitInformation,&limits,sizeof(limits))) {
        log(L"JOB_SETUP_FAILED",GetLastError());
        close_worker();
        return false;
    }
    std::wstring command=quote(g.python)+L" -E -s -B -X utf8 -m development.step11.worker --state "+quote(g.state)
        +L" --pipe "+quote(pipe_name)+L" --generation "+quote(id)+L" --scenario "+quote(g.scenario);
    if (g.feature_study) command+=L" --feature-study";
    STARTUPINFOW start{};
    start.cb=sizeof(start);
    start.dwFlags=STARTF_USESHOWWINDOW;
    start.wShowWindow=SW_HIDE;
    PROCESS_INFORMATION process{};
    if (!CreateProcessW(g.python.c_str(),command.data(),nullptr,nullptr,FALSE,
                        CREATE_NO_WINDOW|CREATE_SUSPENDED,nullptr,g.repo.c_str(),&start,&process)) {
        log(L"WORKER_CREATE_FAILED",GetLastError());
        close_worker();
        return false;
    }
    g.child=process.hProcess;
    g.pid=process.dwProcessId;
    g.assigned=AssignProcessToJobObject(g.job,g.child)!=FALSE;
    if (!g.assigned || ResumeThread(process.hThread)==static_cast<DWORD>(-1)) {
        log(L"WORKER_CONTAINMENT_FAILED",GetLastError());
        TerminateProcess(g.child,failure_exit);
        CloseHandle(process.hThread);
        close_worker();
        return false;
    }
    CloseHandle(process.hThread);
    g.last_heartbeat=now;
    g.micro_at=now;
    log(L"WORKER_STARTED",g.pid);
    return true;
}

bool send(const std::string& message) {
    if (!g.pipe_ready) return false;
    DWORD written=0;
    return WriteFile(g.pipe,message.data(),static_cast<DWORD>(message.size()),&written,nullptr)
        && written==message.size();
}

std::wstring alert_text(const std::string& code) {
    if (code=="DATA_FLOW_BLOCKED") return L"Offline data flow blocked. The route is WAIT.";
    if (code=="SYNTHETIC_MARGIN_STRESS") return L"Synthetic margin stress threshold reached.";
    if (code=="SYNTHETIC_RISK_ALERT") return L"Synthetic sentinel detected a risk condition.";
    if (code=="WORKER_CYCLE_BLOCKED") return L"Cycle blocked. See the recovery journal and worker log.";
    if (code=="WORKER_HEARTBEAT_TIMEOUT") return L"Worker heartbeat timed out. Recovery is in progress.";
    return {};
}

void notify(const std::string& code) {
    const auto text=alert_text(code);
    if (text.empty()) return;
    try {
        using namespace winrt::Windows::Data::Xml::Dom;
        using namespace winrt::Windows::UI::Notifications;
        XmlDocument xml;
        xml.LoadXml(winrt::hstring(L"<toast scenario=\"urgent\"><visual><binding template=\"ToastGeneric\">"
            L"<text>MillenniumShield</text><text>"+text+L"</text></binding></visual>"
            L"<audio silent=\"true\"/></toast>"));
        ToastNotificationManager::CreateToastNotifier(app_id).Show(ToastNotification(xml));
        log(L"TOAST_SUBMITTED");
    } catch (const winrt::hresult_error& err) {
        log(L"TOAST_SUBMISSION_FAILED",static_cast<unsigned long>(err.code().value));
    }
    if (code=="SYNTHETIC_MARGIN_STRESS" || code=="WORKER_HEARTBEAT_TIMEOUT")
        Beep(800,160);
}

NOTIFYICONDATAW tray() {
    NOTIFYICONDATAW icon{};
    icon.cbSize=sizeof(icon);
    icon.hWnd=g.window;
    icon.uID=1;
    icon.uFlags=NIF_MESSAGE|NIF_ICON|NIF_TIP;
    icon.uCallbackMessage=tray_event;
    icon.hIcon=LoadIconW(nullptr,g.child && g.alert.empty()?IDI_APPLICATION:IDI_WARNING);
    wcscpy_s(icon.szTip,g.child && g.alert.empty()?L"MillenniumShield - offline worker":
        L"MillenniumShield - alert or recovering");
    return icon;
}

void refresh_tray() {
    auto icon=tray();
    g.tray_ready=Shell_NotifyIconW(g.tray_ready?NIM_MODIFY:NIM_ADD,&icon)!=FALSE;
}

void receive(ULONGLONG now) {
    if (!g.pipe_ready) {
        if (!ConnectNamedPipe(g.pipe,nullptr) && GetLastError()!=ERROR_PIPE_CONNECTED) return;
        ULONG pid=0;
        if (!GetNamedPipeClientProcessId(g.pipe,&pid) || pid!=g.pid) {
            DisconnectNamedPipe(g.pipe);
            log(L"PIPE_CLIENT_PID_REJECTED",pid);
            return;
        }
        g.pipe_ready=true;
        g.micro_at=now;
    }
    for (int remaining=16; remaining>0; --remaining) {
        DWORD available=0;
        if (!PeekNamedPipe(g.pipe,nullptr,0,nullptr,&available,nullptr) || !available) return;
        char buffer[129]{};
        DWORD read=0;
        if (!ReadFile(g.pipe,buffer,128,&read,nullptr) || !read) return;
        const std::string message(buffer,read);
        if (message=="H") g.last_heartbeat=now;
        else if (g.pending_slot && message=="Q "+std::to_string(g.pending_slot)) {
            log(L"CYCLE_ACCEPTED",g.pending_slot);
            g.pending_slot=0;
        } else if (message.starts_with("A ")) {
            const std::string payload=message.substr(2);
            const auto split=payload.find(' ');
            const std::string code=split==std::string::npos?payload:payload.substr(0,split);
            if (code=="CLEAR") {
                g.alert.clear();
                g.alert_key.clear();
            } else if (payload!=g.alert_key && !alert_text(code).empty()) {
                g.alert=code;
                g.alert_key=payload;
                notify(code);
            }
            refresh_tray();
        }
    }
}

void tick() {
    const ULONGLONG now=GetTickCount64();
    const auto utc=static_cast<long long>(std::time(nullptr));
    const auto slot=utc-utc%cycle_seconds;
    if (slot>g.last_slot) {
        if (slot-g.last_slot>cycle_seconds)
            log(L"CYCLE_CLOCK_GAP",static_cast<unsigned long long>((slot-g.last_slot)/cycle_seconds-1));
        g.last_slot=slot;
        if (g.pending_slot) log(L"CYCLE_SLOT_COALESCED",g.pending_slot);
        g.pending_slot=slot;
    }
    if (g.child) {
        if (WaitForSingleObject(g.child,0)==WAIT_OBJECT_0) {
            DWORD status=0;
            GetExitCodeProcess(g.child,&status);
            log(L"WORKER_EXIT",status);
            close_worker();
            g.next_start=now+retry_ms;
            refresh_tray();
        } else {
            receive(now);
            if (!g.terminating && now-g.last_heartbeat>=heartbeat_timeout_ms) {
                log(L"WORKER_HEARTBEAT_TIMEOUT",g.pid);
                g.alert="WORKER_HEARTBEAT_TIMEOUT";
                g.alert_key=g.alert+":"+std::to_string(g.pid)+":"+std::to_string(now);
                notify(g.alert);
                if (TerminateJobObject(g.job,failure_exit)) {
                    g.terminating=true;
                    g.pipe_ready=false;
                }
                refresh_tray();
            }
        }
    }
    if (!g.child && now>=g.next_start) {
        if (!launch(now)) {
            log(L"WORKER_RETRY_PENDING",GetLastError());
            g.next_start=now+retry_ms;
        }
        refresh_tray();
    }
    if (g.pipe_ready) {
        if (g.pending_slot) send("RUN "+std::to_string(g.pending_slot));
        if (now>=g.micro_at && send("SCAN")) {
            refresh_tray();
            g.micro_at=now+minute_ms;
        }
    }
}

LRESULT CALLBACK dispatch(HWND window, UINT message, WPARAM param, LPARAM detail) {
    if (message==g.taskbar_created) {
        g.tray_ready=false;
        refresh_tray();
        return 0;
    }
    switch (message) {
    case WM_TIMER:
        if (param==poll_timer) tick();
        return 0;
    case tray_event:
        if (detail==WM_RBUTTONUP) {
            POINT pos{};
            GetCursorPos(&pos);
            HMENU menu=CreatePopupMenu();
            if (menu) {
                AppendMenuW(menu,MF_STRING,exit_item,L"Exit MillenniumShield");
                SetForegroundWindow(window);
                if (TrackPopupMenu(menu,TPM_RETURNCMD|TPM_NONOTIFY,pos.x,pos.y,0,window,nullptr)==exit_item)
                    PostMessageW(window,WM_CLOSE,0,0);
                DestroyMenu(menu);
            }
        }
        return 0;
    case WM_DESTROY: {
        KillTimer(window,poll_timer);
        if (g.child && send("STOP")) WaitForSingleObject(g.child,2000);
        close_worker();
        auto icon=tray();
        Shell_NotifyIconW(NIM_DELETE,&icon);
        PostQuitMessage(0);
        return 0;
    }
    default:
        return DefWindowProcW(window,message,param,detail);
    }
}

bool is_local_absolute(const std::wstring& path) {
    if (path.size()<3 || path[1]!=L':' || (path[2]!=L'\\' && path[2]!=L'/')) return false;
    const wchar_t drive[]{path[0],L':',L'\\',L'\0'};
    const UINT kind=GetDriveTypeW(drive);
    return kind==DRIVE_FIXED || kind==DRIVE_REMOVABLE || kind==DRIVE_RAMDISK;
}

bool is_local_state_directory(const std::wstring& path) {
    wchar_t full[32768]{};
    DWORD bytes=GetFullPathNameW(path.c_str(),32768,full,nullptr);
    if (!bytes || bytes>=32768) return false;
    auto valid_directory=[](const wchar_t* name) {
        const DWORD attr=GetFileAttributesW(name);
        return attr!=INVALID_FILE_ATTRIBUTES && (attr&FILE_ATTRIBUTE_DIRECTORY)
            && !(attr&FILE_ATTRIBUTE_REPARSE_POINT);
    };
    for (wchar_t* p=full+3;*p;++p) {
        if (*p!=L'\\') continue;
        *p=L'\0';
        const bool valid=valid_directory(full);
        *p=L'\\';
        if (!valid) return false;
    }
    return valid_directory(full);
}

int register_toast() {
    try {
        wchar_t exe[32768]{};
        DWORD len=GetModuleFileNameW(nullptr,exe,32768);
        if (!len || len>=32768) return 2;
        PWSTR directory=nullptr;
        winrt::check_hresult(SHGetKnownFolderPath(FOLDERID_Programs,0,nullptr,&directory));
        const std::wstring path=std::wstring(directory)+L"\\MillenniumShield Guardian.lnk";
        CoTaskMemFree(directory);
        if (GetFileAttributesW(path.c_str())!=INVALID_FILE_ATTRIBUTES) return 3;
        auto link=winrt::create_instance<IShellLinkW>(CLSID_ShellLink);
        winrt::check_hresult(link->SetPath(exe));
        auto props=link.as<IPropertyStore>();
        PROPVARIANT value{};
        winrt::check_hresult(InitPropVariantFromString(app_id,&value));
        auto result=props->SetValue(PKEY_AppUserModel_ID,value);
        PropVariantClear(&value);
        winrt::check_hresult(result);
        winrt::check_hresult(props->Commit());
        winrt::check_hresult(link.as<IPersistFile>()->Save(path.c_str(),TRUE));
        return 0;
    } catch (const winrt::hresult_error&) {
        return 2;
    }
}
}  // namespace

int WINAPI wWinMain(HINSTANCE instance,HINSTANCE,LPWSTR,int) {
    int count=0;
    LPWSTR* argv=CommandLineToArgvW(GetCommandLineW(),&count);
    if (!argv) return 2;
    const bool registration=count==2 && std::wstring(argv[1])==L"--register-toast";
    bool valid=true;
    for (int i=1; valid && !registration && i<count; ++i) {
        const std::wstring key=argv[i];
        if (key==L"--feature-study") g.feature_study=true;
        else if (i+1>=count) valid=false;
        else if (key==L"--repo" && g.repo.empty()) g.repo=argv[++i];
        else if (key==L"--python" && g.python.empty()) g.python=argv[++i];
        else if (key==L"--state" && g.state.empty()) g.state=argv[++i];
        else if (key==L"--scenario") g.scenario=argv[++i];
        else valid=false;
    }
    LocalFree(argv);
    try { winrt::init_apartment(winrt::apartment_type::single_threaded); }
    catch (const winrt::hresult_error&) { return 2; }
    if (registration) return register_toast();
    if (!valid || !is_local_absolute(g.repo) || !is_local_absolute(g.python) || !is_local_absolute(g.state)
        || g.scenario.find_first_not_of(L"ABCDEFGHIJKLMNOPQRSTUVWXYZ_")!=std::wstring::npos) return 2;
    if (!is_local_state_directory(g.state)) return 2;
    HANDLE mutex=CreateMutexW(nullptr,TRUE,mutex_name);
    if (!mutex) return GetLastError()==ERROR_ACCESS_DENIED?4:2;
    if (GetLastError()==ERROR_ALREADY_EXISTS) {
        CloseHandle(mutex);
        return 4;
    }
    g.log_path=g.state+L"\\guardian.log";
    g.taskbar_created=RegisterWindowMessageW(L"TaskbarCreated");
    SetCurrentProcessExplicitAppUserModelID(app_id);
    WNDCLASSW cls{};
    cls.lpfnWndProc=dispatch;
    cls.hInstance=instance;
    cls.lpszClassName=window_class;
    if (!RegisterClassW(&cls)) return 2;
    g.window=CreateWindowExW(0,window_class,L"MillenniumShield",WS_OVERLAPPED,
                             0,0,0,0,nullptr,nullptr,instance,nullptr);
    if (!g.window || !SetTimer(g.window,poll_timer,1000,nullptr)) return 2;
    const auto now=static_cast<long long>(std::time(nullptr));
    g.last_slot=now-now%cycle_seconds;
    if (now%cycle_seconds<2) g.pending_slot=g.last_slot;
    refresh_tray();
    tick();
    MSG msg{};
    while (GetMessageW(&msg,nullptr,0,0)>0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    close_worker();
    ReleaseMutex(mutex);
    CloseHandle(mutex);
    return 0;
}
