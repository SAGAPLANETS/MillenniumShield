#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <shellapi.h>
#include <winrt/base.h>

#include "snapshot.h"
#include <algorithm>
#include <condition_variable>
#include <cstring>
#include <mutex>
#include <optional>
#include <thread>
#include <utility>

namespace {
constexpr UINT snapshot_ready=WM_APP+1;
constexpr UINT_PTR poll_timer=1;
constexpr WORD refresh_id=101, copy_id=102;
constexpr wchar_t app_name[]=L"千禧年之盾 · Step 12 指挥台";
constexpr std::array<const wchar_t*,4> titles{
    L"市场与日历",L"网格与持仓",L"风险与告警",L"系统与审计"
};

std::wstring system_clock_text() {
    SYSTEMTIME t{};
    GetSystemTime(&t);
    wchar_t result[32]{};
    swprintf_s(result,L"%04u-%02u-%02u %02u:%02u:%02u UTC",
               static_cast<unsigned>(t.wYear),static_cast<unsigned>(t.wMonth),
               static_cast<unsigned>(t.wDay),static_cast<unsigned>(t.wHour),
               static_cast<unsigned>(t.wMinute),static_cast<unsigned>(t.wSecond));
    return result;
}

void copy_to_clipboard(HWND window,const std::wstring& text) {
    const size_t bytes=(text.size()+1)*sizeof(wchar_t);
    const HGLOBAL data=GlobalAlloc(GMEM_MOVEABLE,bytes);
    if(!data) return;
    if(void* ptr=GlobalLock(data)) { std::memcpy(ptr,text.c_str(),bytes); GlobalUnlock(data); }
    else { GlobalFree(data); return; }
    if(!OpenClipboard(window)) { GlobalFree(data); return; }
    if(!EmptyClipboard()||!SetClipboardData(CF_UNICODETEXT,data)) GlobalFree(data);
    CloseClipboard();
}

struct Arguments {
    step12::Options options;
    std::wstring expected;
    bool check{};
};

std::optional<Arguments> arguments() {
    int count=0;
    LPWSTR* args=CommandLineToArgvW(GetCommandLineW(),&count);
    if(!args) return std::nullopt;
    Arguments out;
    bool ok=true;
    for(int i=1;i<count && ok;++i) {
        const std::wstring key=args[i];
        if(key==L"--check-state"&&!out.check) {
            out.check=true;
            continue;
        }
        if((key==L"--sealed-rest"||key==L"--live-rest")&&out.options.mode==step12::Mode::Synthetic) {
            out.options.mode=key==L"--sealed-rest"?step12::Mode::SealedRest:step12::Mode::LiveRest;
            continue;
        }
        std::wstring* target=nullptr;
        if(key==L"--repo") target=&out.options.repo;
        if(key==L"--python") target=&out.options.python;
        if(key==L"--state") target=&out.options.state;
        if(key==L"--expected-hash") target=&out.expected;
        if(!target||!target->empty()||i+1==count) ok=false;
        else *target=args[++i];
    }
    LocalFree(args);
    if(!ok||(!out.check&&!out.expected.empty())||!step12::local_path(out.options.repo)||
       !step12::local_path(out.options.python)||!step12::local_path(out.options.state))
        return std::nullopt;
    return out;
}

class Dashboard {
public:
    explicit Dashboard(step12::Options options): options_(std::move(options)) {}

    static LRESULT CALLBACK window_proc(HWND window,UINT message,WPARAM wparam,LPARAM lparam) {
        if(message==WM_NCCREATE) {
            const auto cs=reinterpret_cast<CREATESTRUCTW*>(lparam);
            auto self=static_cast<Dashboard*>(cs->lpCreateParams);
            self->window_=window;
            SetWindowLongPtrW(window,GWLP_USERDATA,reinterpret_cast<LONG_PTR>(self));
        }
        auto self=reinterpret_cast<Dashboard*>(GetWindowLongPtrW(window,GWLP_USERDATA));
        return self?self->dispatch(message,wparam,lparam):DefWindowProcW(window,message,wparam,lparam);
    }

    ~Dashboard() {
        if(reader_.joinable()) {
            reader_.request_stop();
            reader_.join();
        }
        if(font_) DeleteObject(font_);
    }

private:
    HWND child(const wchar_t* cls,const wchar_t* label,DWORD style,WORD id=0,DWORD extended=0) {
        return CreateWindowExW(extended,cls,label,WS_CHILD|WS_VISIBLE|style,0,0,0,0,window_,
                               reinterpret_cast<HMENU>(static_cast<UINT_PTR>(id)),GetModuleHandleW(nullptr),nullptr);
    }

    bool create_controls() {
        gates_=child(L"STATIC",options_.mode==step12::Mode::LiveRest
            ? L"独立授权 OKX 实采  |  生产 AUTH_EXHAUSTED  |  真实预测 ABSTAIN  |  真实路由 WAIT"
            : options_.mode==step12::Mode::SealedRest
            ? L"REST 行情分析证据  |  AUTH_EXHAUSTED  |  真实预测 ABSTAIN  |  真实路由 WAIT"
            : L"离线合成  |  AUTH_EXHAUSTED  |  真实预测 ABSTAIN  |  真实路由 WAIT",SS_LEFT);
        status_=child(L"STATIC",L"正在读取本地审计快照…",SS_LEFT);
        refresh_=child(L"BUTTON",L"刷新",WS_TABSTOP|BS_PUSHBUTTON,refresh_id);
        copy_=child(L"BUTTON",L"复制证据哈希",WS_TABSTOP|BS_PUSHBUTTON,copy_id);
        EnableWindow(copy_,FALSE);
        for(size_t i=0;i<titles.size();++i) {
            groups_[i]=child(L"BUTTON",titles[i],BS_GROUPBOX);
            panes_[i]=child(L"EDIT",L"等待同源快照",WS_TABSTOP|WS_VSCROLL|ES_MULTILINE|
                            ES_AUTOVSCROLL|ES_READONLY,0,WS_EX_CLIENTEDGE);
            if(!groups_[i]||!panes_[i]) return false;
        }
        if(!gates_||!status_||!refresh_||!copy_) return false;
        update_font();
        return SetTimer(window_,poll_timer,10000,nullptr)!=0;
    }

    int px(int size) const { return MulDiv(size,static_cast<int>(GetDpiForWindow(window_)),96); }

    void update_font() {
        const auto font=CreateFontW(-px(16),0,0,0,FW_NORMAL,FALSE,FALSE,FALSE,DEFAULT_CHARSET,
                                    OUT_DEFAULT_PRECIS,CLIP_DEFAULT_PRECIS,DEFAULT_QUALITY,
                                    DEFAULT_PITCH,L"Microsoft YaHei UI");
        if(!font) return;
        for(auto handle:{gates_,status_,refresh_,copy_})
            SendMessageW(handle,WM_SETFONT,reinterpret_cast<WPARAM>(font),TRUE);
        for(size_t i=0;i<panes_.size();++i) {
            SendMessageW(groups_[i],WM_SETFONT,reinterpret_cast<WPARAM>(font),TRUE);
            SendMessageW(panes_[i],WM_SETFONT,reinterpret_cast<WPARAM>(font),TRUE);
        }
        if(font_) DeleteObject(font_);
        font_=font;
    }

    void layout(int width,int height) const {
        const int pad=px(12), gap=px(10), top=px(60);
        const int half_width=std::max((width-2*pad-gap)/2,1);
        const int half_height=std::max((height-top-pad-gap)/2,1);
        MoveWindow(gates_,pad,px(7),std::max(width-2*pad,1),px(22),TRUE);
        MoveWindow(status_,pad,px(33),std::max(width-px(246),1),px(22),TRUE);
        MoveWindow(refresh_,width-px(218),px(30),px(80),px(25),TRUE);
        MoveWindow(copy_,width-px(130),px(30),px(118),px(25),TRUE);
        for(size_t i=0;i<groups_.size();++i) {
            const int x=pad+static_cast<int>(i%2)*(half_width+gap);
            const int y=top+static_cast<int>(i/2)*(half_height+gap);
            MoveWindow(groups_[i],x,y,half_width,half_height,TRUE);
            MoveWindow(panes_[i],x+px(8),y+px(22),std::max(half_width-px(16),1),
                       std::max(half_height-px(30),1),TRUE);
        }
    }

    void refresh() {
        if(busy_) return;
        busy_=true;
        EnableWindow(refresh_,FALSE);
        {
            const std::scoped_lock lock(mailbox_mutex_);
            read_pending_=true;
        }
        requested_.notify_one();
    }

    void read_loop(std::stop_token stop) {
        bool initialized=false;
        try {
            winrt::init_apartment();
            initialized=true;
        } catch(const winrt::hresult_error&) {}
        while(!stop.stop_requested()) {
            {
                std::unique_lock lock(mailbox_mutex_);
                if(!requested_.wait(lock,stop,[this] { return read_pending_; })) break;
                read_pending_=false;
            }
            step12::ReadResult result;
            try {
                if(initialized) result=step12::read_snapshot(options_,stop);
                else result.error=L"本机 JSON 读取环境初始化失败";
            } catch(...) {
                result.error=L"本机快照读取异常";
            }
            if(stop.stop_requested()) break;
            {
                const std::scoped_lock lock(mailbox_mutex_);
                mailbox_=std::move(result);
            }
            PostMessageW(window_,snapshot_ready,0,0);
        }
        if(initialized) winrt::uninit_apartment();
    }

    void show_result() {
        std::optional<step12::ReadResult> result;
        {
            const std::scoped_lock lock(mailbox_mutex_);
            result.swap(mailbox_);
        }
        if(!result) return;
        busy_=false;
        EnableWindow(refresh_,TRUE);
        if(!*result) {
            const std::wstring status=last_refresh_.empty()
                ?L"数据 BLIND  ·  "+result->error
                :L"数据 BLIND  ·  历史快照  "+last_refresh_+L"  ·  "+result->error;
            SetWindowTextW(status_,status.c_str());
            return;
        }
        auto& next=result->snapshot;
        for(auto pane:panes_) SendMessageW(pane,WM_SETREDRAW,FALSE,0);
        for(size_t i=0;i<panes_.size();++i) {
            if(active_.panels[i]!=next.panels[i]) SetWindowTextW(panes_[i],next.panels[i].c_str());
        }
        active_=std::move(next);
        last_refresh_=system_clock_text();
        const std::wstring status=(options_.mode!=step12::Mode::Synthetic?L"已读取行情分析收据  ":
            active_.completed?L"已读取完整时隙  ":L"尚无完整时隙  ")+last_refresh_;
        SetWindowTextW(status_,status.c_str());
        EnableWindow(copy_,active_.completed);
        for(auto pane:panes_) {
            SendMessageW(pane,WM_SETREDRAW,TRUE,0);
            InvalidateRect(pane,nullptr,TRUE);
        }
    }

    LRESULT dispatch(UINT message,WPARAM wparam,LPARAM lparam) {
        switch(message) {
        case WM_CREATE:
            if(!create_controls()) return -1;
            reader_=std::jthread([this](std::stop_token stop) { read_loop(stop); });
            refresh();
            return 0;
        case WM_SIZE:
            if(wparam!=SIZE_MINIMIZED) layout(LOWORD(lparam),HIWORD(lparam));
            return 0;
        case WM_DPICHANGED: {
            update_font();
            const auto r=reinterpret_cast<RECT*>(lparam);
            SetWindowPos(window_,nullptr,r->left,r->top,r->right-r->left,r->bottom-r->top,
                         SWP_NOZORDER|SWP_NOACTIVATE);
            return 0;
        }
        case WM_GETMINMAXINFO: {
            auto info=reinterpret_cast<MINMAXINFO*>(lparam);
            info->ptMinTrackSize={px(640),px(470)};
            return 0;
        }
        case WM_COMMAND:
            if(LOWORD(wparam)==refresh_id) refresh();
            if(LOWORD(wparam)==copy_id&&active_.completed) copy_to_clipboard(window_,active_.evidence_hash);
            return 0;
        case WM_TIMER:
            if(wparam==poll_timer) refresh();
            return 0;
        case snapshot_ready:
            show_result();
            return 0;
        case WM_DESTROY:
            KillTimer(window_,poll_timer);
            reader_.request_stop();
            PostQuitMessage(0);
            return 0;
        default:
            return DefWindowProcW(window_,message,wparam,lparam);
        }
    }

    step12::Options options_;
    HWND window_{},gates_{},status_{},refresh_{},copy_{};
    std::array<HWND,4> groups_{},panes_{};
    HFONT font_{};
    bool busy_{};
    std::wstring last_refresh_;
    step12::Snapshot active_;
    std::mutex mailbox_mutex_;
    std::condition_variable_any requested_;
    bool read_pending_{};
    std::optional<step12::ReadResult> mailbox_;
    std::jthread reader_;
};
}

int WINAPI wWinMain(HINSTANCE instance,HINSTANCE,PWSTR,int show) {
    const auto args=arguments();
    if(!args) return 2;
    if(args->check) {
        try {
            winrt::init_apartment();
            const auto result=step12::read_snapshot(args->options);
            winrt::uninit_apartment();
            return result&&(args->expected.empty()||args->expected==result.snapshot.evidence_hash)?0:3;
        } catch(...) {
            return 3;
        }
    }
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    WNDCLASSW cls{};
    cls.lpfnWndProc=Dashboard::window_proc;
    cls.hInstance=instance;
    cls.hCursor=LoadCursorW(nullptr,IDC_ARROW);
    cls.hIcon=LoadIconW(nullptr,IDI_APPLICATION);
    cls.hbrBackground=GetSysColorBrush(COLOR_BTNFACE);
    cls.lpszClassName=L"MillenniumShieldStep12";
    if(!RegisterClassW(&cls)) return 4;
    Dashboard dashboard(args->options);
    RECT work{};
    SystemParametersInfoW(SPI_GETWORKAREA,0,&work,0);
    const auto dpi=static_cast<int>(GetDpiForSystem());
    const auto width=std::min<LONG>(MulDiv(1240,dpi,96),work.right-work.left);
    const auto height=std::min<LONG>(MulDiv(720,dpi,96),work.bottom-work.top);
    const auto window=CreateWindowExW(WS_EX_CONTROLPARENT,cls.lpszClassName,app_name,
        WS_OVERLAPPEDWINDOW,work.left+(work.right-work.left-width)/2,
        work.top+(work.bottom-work.top-height)/2,width,height,nullptr,nullptr,instance,&dashboard);
    if(!window) return 4;
    ShowWindow(window,show);
    MSG message{};
    BOOL next=0;
    while((next=GetMessageW(&message,nullptr,0,0))>0) {
        if(!IsDialogMessageW(window,&message)) {
            TranslateMessage(&message);
            DispatchMessageW(&message);
        }
    }
    return next<0?4:static_cast<int>(message.wParam);
}
