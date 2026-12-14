#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <winrt/base.h>
#include <winrt/Windows.Data.Json.h>
#include <winrt/Windows.Foundation.Collections.h>

#include "snapshot.h"
#include <algorithm>
#include <cmath>
#include <cwchar>
#include <cwctype>
#include <iomanip>
#include <sstream>
#include <stdexcept>
#include <utility>
#include <vector>

namespace step12 {
namespace {
using namespace winrt::Windows::Data::Json;
constexpr auto max_body=2u*1024u*1024u;
constexpr auto timeout_ms=8000ull;
constexpr auto ticks_per_second=10000000ull;
const wchar_t* const missing=L"不可用";

class Handle {
public:
    explicit Handle(HANDLE value=nullptr): value_(value) {}
    ~Handle() { reset(); }
    Handle(const Handle&)=delete;
    Handle& operator=(const Handle&)=delete;
    HANDLE get() const { return value_; }
    explicit operator bool() const { return value_ && value_!=INVALID_HANDLE_VALUE; }
    void reset(HANDLE value=nullptr) {
        if (*this) CloseHandle(value_);
        value_=value;
    }
private:
    HANDLE value_;
};

class Inheritance {
public:
    Inheritance() {
        SIZE_T size=0;
        InitializeProcThreadAttributeList(nullptr,1,0,&size);
        storage_.resize(size);
        if (size) {
            auto ptr=reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(storage_.data());
            if (InitializeProcThreadAttributeList(ptr,1,0,&size)) list_=ptr;
        }
    }
    ~Inheritance() { if(list_) DeleteProcThreadAttributeList(list_); }
    LPPROC_THREAD_ATTRIBUTE_LIST get() const { return list_; }
    bool set(HANDLE (&handles)[2]) const {
        return list_ && UpdateProcThreadAttribute(list_,0,PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                                    handles,sizeof(handles),nullptr,nullptr);
    }
private:
    std::vector<unsigned char> storage_;
    LPPROC_THREAD_ATTRIBUTE_LIST list_{};
};

ReadResult failure(const wchar_t* text) { return {{},text}; }

std::wstring quote(const std::wstring& input) {
    std::wstring out=L"\"";
    size_t slashes=0;
    for(wchar_t c:input) {
        if(c==L'\\') { ++slashes; continue; }
        out.append(c==L'"'?2*slashes+1:slashes,L'\\');
        slashes=0;
        out+=c;
    }
    out.append(2*slashes,L'\\');
    return out+L'"';
}

IJsonValue field(const JsonObject& obj,const wchar_t* key) {
    return obj.GetNamedValue(key,JsonValue::CreateNullValue());
}

JsonObject maybe_object(const JsonObject& obj,const wchar_t* key) {
    const auto value=field(obj,key);
    if(value.ValueType()==JsonValueType::Null) return JsonObject{};
    if(value.ValueType()!=JsonValueType::Object) throw std::invalid_argument("expected object");
    return value.GetObject();
}

std::wstring text(const JsonObject& obj,const wchar_t* key) {
    const auto value=field(obj,key);
    if(value.ValueType()!=JsonValueType::String) return missing;
    auto s=std::wstring(value.GetString());
    for(wchar_t& c:s) if(c<32) c=L' ';
    return s;
}

std::wstring number(const JsonObject& obj,const wchar_t* key,int decimals=4) {
    const auto value=field(obj,key);
    if(value.ValueType()!=JsonValueType::Number || !std::isfinite(value.GetNumber())) return missing;
    std::wostringstream out;
    out<<std::fixed<<std::setprecision(decimals)<<value.GetNumber();
    return out.str();
}

void line(std::wstring& pane,const wchar_t* name,const std::wstring& value) {
    pane.append(name).append(L"  ").append(value).append(L"\r\n");
}

bool hash_ok(const std::wstring& hash) {
    return hash.size()==64 && std::all_of(hash.begin(),hash.end(),
        [](wchar_t c){ return (c>=L'0' && c<=L'9')||(c>=L'a' && c<=L'f'); });
}

bool safe(const JsonObject& root,Mode mode) {
    return text(root,L"scope")== (mode==Mode::LiveRest?L"LIVE_REST":mode==Mode::SealedRest?L"SEALED_REST":L"SYNTHETIC")
        && text(root,L"AUTHORIZATION")==L"AUTH_EXHAUSTED"
        && root.GetNamedNumber(L"NEW_GETS",-1)==0 && root.GetNamedNumber(L"PIT_VALID",-1)==0
        && text(root,L"STEP05_REAL_FORECAST")==L"ABSTAIN" && text(root,L"STEP06_REAL_ROUTE")==L"WAIT"
        && text(root,L"FORMAL_TRADE_PERMISSION")==L"DENY" && text(root,L"AUTO_TRADE")==L"PROHIBITED";
}

unsigned long long from_systemtime(const SYSTEMTIME& t) {
    FILETIME ft{};
    if(!SystemTimeToFileTime(&t,&ft)) return 0;
    return (static_cast<unsigned long long>(ft.dwHighDateTime)<<32)|ft.dwLowDateTime;
}

unsigned long long parse_utc(const std::wstring& text) {
    if(text.size()<20 || text.size()>28 || text.back()!=L'Z') return 0;
    if(text[4]!=L'-'||text[7]!=L'-'||text[10]!=L'T'||text[13]!=L':'||text[16]!=L':') return 0;
    if(text.size()>20 && text[19]!=L'.') return 0;
    for(size_t i=0; i+1<text.size(); ++i) {
        if(i==4||i==7||i==10||i==13||i==16||i==19) continue;
        if(text[i]<L'0' || text[i]>L'9') return 0;
    }
    if(text.size()==21) return 0;
    const auto part=[&](size_t from,size_t count) {
        return static_cast<WORD>(std::stoi(text.substr(from,count)));
    };
    SYSTEMTIME t{};
    t.wYear=part(0,4); t.wMonth=part(5,2); t.wDay=part(8,2);
    t.wHour=part(11,2); t.wMinute=part(14,2); t.wSecond=part(17,2);
    const auto base=from_systemtime(t);
    if(!base) return 0;
    unsigned long long fraction=0;
    for(size_t i=20;i+1<text.size();++i) fraction=10*fraction+static_cast<unsigned>(text[i]-L'0');
    for(size_t n=text.size()>20?text.size()-21:0;n<7;++n) fraction*=10;
    return base+fraction;
}

std::wstring heartbeat_health(const JsonObject& worker,unsigned long long now) {
    if(worker.Size()==0) return L"无心跳记录";
    const auto ts=parse_utc(text(worker,L"last_heartbeat_timestamp"));
    if(!ts || ts>now) return L"心跳时钟异常";
    if(now-ts>=180*ticks_per_second) return L"心跳过期（≥180 秒）";
    return text(worker,L"status");
}

std::wstring slot_text(double seconds) {
    constexpr auto epoch=116444736000000000ull;
    constexpr auto max_seconds=(0x7fffffffffffffffull-epoch)/ticks_per_second;
    if(seconds>static_cast<double>(max_seconds)) throw std::invalid_argument("invalid slot time");
    const auto value=epoch+static_cast<unsigned long long>(seconds)*ticks_per_second;
    FILETIME ft{static_cast<DWORD>(value),static_cast<DWORD>(value>>32)};
    SYSTEMTIME utc{};
    if(!FileTimeToSystemTime(&ft,&utc)) throw std::invalid_argument("invalid slot time");
    wchar_t formatted[32]{};
    swprintf_s(formatted,L"%04u-%02u-%02u %02u:%02u UTC",
               static_cast<unsigned>(utc.wYear),static_cast<unsigned>(utc.wMonth),
               static_cast<unsigned>(utc.wDay),static_cast<unsigned>(utc.wHour),
               static_cast<unsigned>(utc.wMinute));
    return formatted;
}

void cursor(std::wstring& panel,const wchar_t* title,const JsonObject& value,bool complete) {
    if(!value.Size()){
        line(panel,title,L"无");
        return;
    }
    const auto slot=value.GetNamedNumber(L"slot",-1);
    const auto step_field=field(value,L"last_completed_step");
    if(step_field.ValueType()!=JsonValueType::Null && step_field.ValueType()!=JsonValueType::Number)
        throw std::invalid_argument("invalid step type");
    const auto step=step_field.ValueType()==JsonValueType::Null?0:step_field.GetNumber();
    if(!std::isfinite(slot)||slot<0||slot>9007199254740991.0||std::fmod(slot,900.0)!=0
        ||!std::isfinite(step)||std::floor(step)!=step||(complete?step!=10:(step!=0&&(step<4||step>9))))
        throw std::invalid_argument("invalid cursor");
    const auto hash=text(value,L"evidence_hash");
    if((step!=0 && !hash_ok(hash)) || (step==0 && field(value,L"evidence_hash").ValueType()!=JsonValueType::Null))
        throw std::invalid_argument("invalid evidence hash");
    line(panel,title,slot_text(slot)+(step?L"  ·  Step "+number(value,L"last_completed_step",0):L"  ·  待执行"));
}

std::wstring calendar_text(const JsonObject& market) {
    const auto calendar=maybe_object(market,L"calendar");
    if(calendar.Size()==0) return missing;
    unsigned available=0, disabled=0, other=0;
    std::wstring details;
    for(auto entry:calendar) {
        if(entry.Value().ValueType()!=JsonValueType::Object) throw std::invalid_argument("calendar entry");
        const auto fact=entry.Value().GetObject();
        const auto state=text(fact,L"status");
        if(state==L"AVAILABLE") {
            ++available;
            auto at=text(fact,L"scheduled_at");
            if(at==missing && text(fact,L"field")==L"scheduled_at") at=text(fact,L"value");
            if(at!=missing && details.empty()) details=L"\r\n下一可用事件  "+std::wstring(entry.Key())+L"  "+at;
        } else if(state==L"DISABLED") ++disabled;
        else ++other;
    }
    return L"可用 "+std::to_wstring(available)+L"  ·  不可用 "+std::to_wstring(other)+
           L"  ·  禁用 "+std::to_wstring(disabled)+details;
}

const wchar_t* const actions[]{L"CONTINUE",L"STOP_ADD",L"REDUCE",L"EXIT_NOW",L"EXIT_REARM"};

ReadResult decode_sealed_rest(const JsonObject& root) {
    const auto market=root.GetNamedObject(L"market");
    const auto grid=root.GetNamedObject(L"grid");
    const auto risk=root.GetNamedObject(L"risk");
    const auto audit=root.GetNamedObject(L"audit");
    const auto tracks=market.GetNamedObject(L"tracks");
    const auto hash=text(audit,L"evidence_hash");
    const auto gate=text(market,L"status");
    const bool gate_ok=(gate==L"READY"||gate==L"DEGRADED"||gate==L"BLOCKED");
    if(!hash_ok(hash)||!gate_ok||(gate==L"BLOCKED"?tracks.Size()!=0:tracks.Size()!=6))
        return failure(L"真实快照的轨道或分析证据无效");
    Snapshot out;
    out.completed=true;
    out.evidence_hash=hash;
    auto& m=out.panels[0];
    line(m,L"市场状态",gate);
    if(market.HasKey(L"fast_state")) {
        const auto fast=text(market,L"fast_state");
        const auto ft=maybe_object(market,L"fast_tracks");
        const auto fresh_val=field(market,L"fresh_tracks");
        const auto fresh_count=(fresh_val.ValueType()==JsonValueType::Array)?fresh_val.GetArray().Size():0u;
        const auto count_suffix=ft.Size()?(L" ("+std::to_wstring(fresh_count)+L"/"+std::to_wstring(ft.Size())+L")"):std::wstring{};
        line(m,L"实时报价 / 标记价 / OI",fast+count_suffix);
        if(fast==L"FRESH"||fast==L"DEGRADED"||fast==L"BLIND") {
            for(auto entry:ft) {
                const auto fitem=entry.Value().GetObject();
                const auto fstate=text(fitem,L"state");
                const auto lsa=text(fitem,L"last_success_at");
                const auto detail=(lsa!=missing)?(fstate+L" · "+lsa):fstate;
                line(m,(L"快轨 "+std::wstring(entry.Key())).c_str(),detail);
            }
        }
    }
    line(m,L"分析时点",text(market,L"as_of"));
    if(gate==L"BLOCKED") {
        line(m,L"阻断原因",text(market,L"reason"));
        line(m,L"阻断轨道",text(market,L"blocked_track"));
        if(field(audit,L"historical_retained").ValueType()==JsonValueType::Boolean
           && audit.GetNamedBoolean(L"historical_retained",false)) {
            line(m,L"历史数据保留",L"已保留（非当前实时状态）");
            line(m,L"历史分析时点",text(audit,L"historical_as_of"));
        }
    } else {
        line(m,L"最新 1H 闭合",text(market,L"last_close_at"));
        const auto pplc=maybe_object(market,L"per_period_last_close");
        for(auto entry:pplc) {
            if(std::wstring(entry.Key())==L"1H") continue;
            if(entry.Value().ValueType()==JsonValueType::String) {
                const auto pval=std::wstring(entry.Value().GetString());
                line(m,(L"最新 "+std::wstring(entry.Key())+L" 闭合").c_str(),pval);
            }
        }
        const auto macro_mode=text(market,L"macro_gate_mode");
        const auto macro_stat=text(market,L"macro_status");
        if(macro_mode==L"OPTIONAL_ADVISORY") {
            line(m,L"宏观依赖",L"可选参考（"+macro_stat+L"，未阻断主链）");
        } else {
            line(m,L"宏观依赖",macro_stat);
        }
        const auto cal_adv=maybe_object(market,L"step03_calendar_advisory");
        if(cal_adv.Size()>0) {
            auto cal_str=text(cal_adv,L"risk_window_state");
            const auto nxt=maybe_object(cal_adv,L"next_event");
            if(nxt.Size()>0) {
                cal_str+=L" · 下次 "+text(nxt,L"event_id")+L" ("+text(nxt,L"scheduled_at_utc")+L")";
            }
            line(m,L"宏观日历窗口",cal_str);
        }
        const auto rv2=maybe_object(market,L"regime_v2");
        if(rv2.Size()>0) {
            for(auto entry:rv2) {
                if(entry.Value().ValueType()!=JsonValueType::Object) continue;
                const auto robj=entry.Value().GetObject();
                const auto ortho=text(robj,L"orthogonal_state");
                const auto vr=number(robj,L"vr",3);
                line(m,(L"正交状态 V2 "+std::wstring(entry.Key())).c_str(),ortho+L" (VR="+vr+L")");
            }
        }
    }
    for(auto entry:tracks) {
        const auto item=entry.Value().GetObject();
        const auto count=number(item,L"bars",0);
        const auto state=text(item,L"classification");
        const auto name=std::wstring(entry.Key());
        const auto label=count+(state==missing?L" 根闭合K线":L" 根闭合K线，候选 "+state);
        line(m,name.c_str(),label);
    }
    auto& g=out.panels[1];
    line(g,L"Step05 预测",text(grid,L"forecast"));
    line(g,L"Step06 路由",text(grid,L"route"));
    line(g,L"Step07–09",L"等待可用预测，未生成网格和处置");
    auto& r=out.panels[2];
    line(r,L"持仓权益",text(risk,L"equity_status"));
    line(r,L"Step10 告警",text(risk,L"alerts_status"));
    if(risk.HasKey(L"per_asset_health")&&field(risk,L"per_asset_health").ValueType()==JsonValueType::Object) {
        const auto pah=risk.GetNamedObject(L"per_asset_health");
        for(auto entry:pah) {
            const auto val=entry.Value().ValueType()==JsonValueType::String?std::wstring(entry.Value().GetString()):std::wstring(missing);
            line(r,(L"单资产 "+std::wstring(entry.Key())).c_str(),val);
        }
    }
    if(risk.HasKey(L"active_alerts")&&field(risk,L"active_alerts").ValueType()==JsonValueType::Array) {
        const auto arr=risk.GetNamedArray(L"active_alerts");
        if(arr.Size()==0) {
            line(r,L"当前有效告警",L"无当前有效告警");
        } else {
            line(r,L"当前有效告警",std::to_wstring(arr.Size())+L" 条");
            for(auto elem:arr) {
                if(elem.ValueType()!=JsonValueType::Object) continue;
                const auto aobj=elem.GetObject();
                const auto summary=text(aobj,L"instrument")+L" · "+text(aobj,L"condition")+L" · "+
                                   text(aobj,L"observed_at")+L" · "+text(aobj,L"source")+L" ["+text(aobj,L"validity")+L"]";
                line(r,L"  [CURRENT]",summary);
            }
        }
    }
    if(risk.HasKey(L"historical_alerts")&&field(risk,L"historical_alerts").ValueType()==JsonValueType::Array) {
        const auto harr=risk.GetNamedArray(L"historical_alerts");
        if(harr.Size()>0) {
            line(r,L"历史告警（非当前有效）",std::to_wstring(harr.Size())+L" 条");
            for(auto elem:harr) {
                if(elem.ValueType()!=JsonValueType::Object) continue;
                const auto hobj=elem.GetObject();
                const auto summary=text(hobj,L"instrument")+L" · "+text(hobj,L"condition")+L" · "+
                                   text(hobj,L"observed_at")+L" · "+text(hobj,L"source")+L" ["+text(hobj,L"validity")+L"]";
                line(r,L"  [HISTORICAL]",summary);
            }
        }
    }
    line(r,L"交易许可",text(root,L"FORMAL_TRADE_PERMISSION"));
    auto& a=out.panels[3];
    line(a,L"数据来源",text(audit,L"source_label"));
    line(a,L"运行 ID",text(audit,L"run_id"));
    if(audit.HasKey(L"trigger")) {
        const auto trig=text(audit,L"trigger");
        if(trig!=missing) line(a,L"触发来源",trig);
    }
    if(audit.HasKey(L"request_slots")) line(a,L"已用请求槽位",number(audit,L"request_slots",0));
    if(audit.HasKey(L"successful_gets")) line(a,L"本次捕获 GET",number(audit,L"successful_gets",0));
    else line(a,L"已核验 K 线收据",number(audit,L"bar_receipts",0));
    line(a,L"闭合 K 线",number(audit,L"closed_bars",0));
    line(a,gate==L"BLOCKED"?L"阻断收据哈希":L"分析证据哈希",hash);
    return {std::move(out),{}};
}
}

bool local_path(const std::wstring& path) {
    if(path.size()<3||path[1]!=L':'||(path[2]!=L'\\'&&path[2]!=L'/')) return false;
    const wchar_t drive[]{path[0],L':',L'\\',0};
    const UINT kind=GetDriveTypeW(drive);
    return kind==DRIVE_FIXED||kind==DRIVE_REMOVABLE||kind==DRIVE_RAMDISK;
}

unsigned long long utc_filetime() {
    FILETIME t{};
    GetSystemTimeAsFileTime(&t);
    return (static_cast<unsigned long long>(t.dwHighDateTime)<<32)|t.dwLowDateTime;
}

ReadResult decode(const std::string& body,unsigned long long now,Mode mode) {
    if(body.empty()||body.size()>max_body) return failure(L"快照大小异常");
    try {
        const auto root=JsonObject::Parse(winrt::to_hstring(body));
        if(text(root,L"schema")!=L"MILLENNIUMSHIELD_STEP12_READ_ONLY_V1"||!safe(root,mode))
            return failure(L"快照契约或安全门禁不匹配");
        if(mode!=Mode::Synthetic) return decode_sealed_rest(root);
        const auto market=root.GetNamedObject(L"market");
        const auto grid=root.GetNamedObject(L"grid");
        const auto risk=root.GetNamedObject(L"risk");
        const auto audit=root.GetNamedObject(L"audit");
        const auto regime=maybe_object(market,L"regime");
        const auto classification=maybe_object(maybe_object(regime,L"math"),L"classification");
        const auto action_values=maybe_object(grid,L"actions");
        const auto sentinel=maybe_object(risk,L"sentinel");
        const auto health=maybe_object(sentinel,L"health");
        const auto worker=maybe_object(audit,L"worker");
        const auto active=maybe_object(audit,L"active");
        const auto complete=maybe_object(audit,L"completed");
        Snapshot out;
        out.completed=complete.Size()!=0;
        auto& m=out.panels[0];
        line(m,L"市场状态",text(regime,L"status"));
        if(!regime.Size()) line(m,L"数据状态",L"等待完整时隙");
        else {
            line(m,L"研判分类",text(classification,L"code"));
            if(classification.Size() && text(classification,L"code")==missing)
                line(m,L"分类原因",text(classification,L"reason"));
        }
        line(m,L"数据截止",text(regime,L"as_of"));
        line(m,L"日历与来源",calendar_text(market));
        auto& g=out.panels[1];
        line(g,L"合成网格区间",number(grid,L"lower")+L"  —  "+number(grid,L"upper"));
        line(g,L"B 建议 / C 对照",text(grid,L"selected")+L" / "+text(grid,L"feature_candidate"));
        line(g,L"真实持仓与逐动作资格",L"不可用");
        for(auto name:actions) line(g,name,number(action_values,name)+L"  （最差净权益）");
        auto& r=out.panels[2];
        line(r,L"权益状态",text(risk,L"equity_status"));
        line(r,L"最近告警",field(risk,L"alert").ValueType()==JsonValueType::Null?
             (out.completed?L"该时隙无告警":L"等待完整时隙"):text(risk,L"alert"));
        line(r,L"告警送达",text(risk,L"delivery"));
        line(r,L"哨兵状态",text(sentinel,L"status"));
        line(r,L"真实敞口与清算价",L"不可用");
        for(const auto* track:{L"BTC-USDT-SWAP:MARK",L"BTC-USDT-SWAP:TRADE",
                               L"ETH-USDT-SWAP:MARK",L"ETH-USDT-SWAP:TRADE"}) {
            if(health.HasKey(track)) line(r,track,text(maybe_object(health,track),L"state"));
        }
        auto& s=out.panels[3];
        line(s,L"心跳判定",heartbeat_health(worker,now));
        line(s,L"最后心跳",text(worker,L"last_heartbeat_timestamp"));
        cursor(s,L"活动时隙",active,false);
        cursor(s,L"已完成时隙",complete,true);
        if(out.completed) {
            out.evidence_hash=text(complete,L"evidence_hash");
            line(s,L"证据哈希",out.evidence_hash);
        }
        return {std::move(out),{}};
    } catch(const winrt::hresult_error&) {
        return failure(L"JSON 损坏或缺少四个数据区域");
    } catch(const std::exception&) {
        return failure(L"快照字段或证据身份无效");
    }
}

ReadResult read_snapshot(const Options& options,std::stop_token stop) {
    if(!local_path(options.repo)||!local_path(options.python)||!local_path(options.state))
        return failure(L"只读进程需要本地绝对路径");
    SECURITY_ATTRIBUTES security{sizeof(security),nullptr,TRUE};
    HANDLE rd=nullptr, wr=nullptr;
    if(!CreatePipe(&rd,&wr,&security,0)) return failure(L"无法创建本地管道");
    Handle reader(rd), writer(wr);
    if(!SetHandleInformation(rd,HANDLE_FLAG_INHERIT,0)) return failure(L"管道继承设置失败");
    Handle null(CreateFileW(L"NUL",GENERIC_READ|GENERIC_WRITE,FILE_SHARE_READ|FILE_SHARE_WRITE,
                           &security,OPEN_EXISTING,0,nullptr));
    Inheritance inherit;
    HANDLE list[]{writer.get(),null.get()};
    if(!null||!inherit.set(list)) return failure(L"只读进程句柄设置失败");
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb=sizeof(startup);
    startup.StartupInfo.dwFlags=STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdOutput=writer.get();
    startup.StartupInfo.hStdInput=startup.StartupInfo.hStdError=null.get();
    startup.lpAttributeList=inherit.get();
    PROCESS_INFORMATION pi{};
    const std::wstring entry=options.mode==Mode::LiveRest
        ? L"development.assembly.verified_rest_view --live-dir "+quote(options.state)
        : options.mode==Mode::SealedRest ? L"development.assembly.verified_rest_view --run-dir "+quote(options.state)
        : L"development.step11.worker --state "+quote(options.state)+L" --read-step12";
    std::wstring command=quote(options.python)+L" -E -s -B -X utf8 -m "+entry;
    if(!CreateProcessW(options.python.c_str(),command.data(),nullptr,nullptr,TRUE,
                        CREATE_NO_WINDOW|EXTENDED_STARTUPINFO_PRESENT,nullptr,options.repo.c_str(),
                        &startup.StartupInfo,&pi)) return failure(L"无法启动本地只读进程");
    Handle process(pi.hProcess), thread(pi.hThread);
    writer.reset();
    const auto started=GetTickCount64();
    std::string body;
    body.reserve(32768);
    for(;;) {
        if(stop.stop_requested()||GetTickCount64()-started>=timeout_ms) {
            TerminateProcess(process.get(),1);
            return failure(L"读取已取消或本机读取超时");
        }
        DWORD available=0;
        if(!PeekNamedPipe(reader.get(),nullptr,0,nullptr,&available,nullptr)) {
            if(GetLastError()==ERROR_BROKEN_PIPE) break;
            TerminateProcess(process.get(),1);
            return failure(L"无法读取本地管道");
        }
        if(available) {
            char chunk[8192];
            DWORD got=0;
            if(!ReadFile(reader.get(),chunk,std::min(available,static_cast<DWORD>(sizeof(chunk))),&got,nullptr)) {
                TerminateProcess(process.get(),1);
                return failure(L"本地管道读取失败");
            }
            if(body.size()+got>max_body) {
                TerminateProcess(process.get(),1);
                return failure(L"快照超过 2 MiB");
            }
            body.append(chunk,got);
        } else if(WaitForSingleObject(process.get(),20)==WAIT_OBJECT_0) {
            // Re-peek once on the next pass to consume bytes written at exit.
            if(!PeekNamedPipe(reader.get(),nullptr,0,nullptr,&available,nullptr)||!available) break;
        }
    }
    DWORD exit=0;
    if(WaitForSingleObject(process.get(),250)!=WAIT_OBJECT_0 ||
        !GetExitCodeProcess(process.get(),&exit)||exit!=0) {
        TerminateProcess(process.get(),1);
        return failure(L"只读日志不可用或校验失败");
    }
    return decode(body,utc_filetime(),options.mode);
}
}
