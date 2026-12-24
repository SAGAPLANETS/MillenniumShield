# Work正式执行任务书｜《千禧年之盾完整版》 Issue #6

**正式任务：** https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/6

**Chat本轮审计结论**：`development/w6/CHAT_INDEPENDENT_AUDIT_ISSUE5_20261114.md`。Issue #5现有W6开发成果可继承，正式release HOLD。Work须在新开发分支完成实际开发与运行，不得只交计划。

# 《千禧年之盾完整版》｜Issue #6 Work 执行任务书：S1持续监测运行态 + W6动态只读联动

**流程位置**：Issue #5 Work提交 `2ff94b77bcaa6f4a740ed9553f7de3aa14863e3e` → Chat审计报告已写回 `dev/w6-unified-readonly-20261114` 的 [CHAT_INDEPENDENT_AUDIT_ISSUE5_20261114.md](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/dev/w6-unified-readonly-20261114/development/w6/CHAT_INDEPENDENT_AUDIT_ISSUE5_20261114.md) → 本Issue #6待Work实际执行 → Chat独立审计。
**Issue #5裁决**：W6界面源码/HTTP证据审核与隔离数据投影行为符合阶段性预期，仍缺 **Chat原字节服务器HTTP实际复跑**；不得冒称已完成生产验收。
**正式发布仍`20261113.3`冻结；所有冻结模型、W8真行情入口、A6真实账户/交易权限禁止更改。**

## 目标（务必完成工程而非计划）
在W6统一只读工作台现有源码基础上，交付可本机启动并实际运行的**S1持续监测服务/状态桥接**：区分受控回放和真实采集，在进程生命周期内持续输出证据、心跳、盲态、采样/报警及送达资格；W6自动读取、展示新状态，且不会把合成/过期数据当作“正在实时监测”。先构建能反复运行的工作台，不再仅展示一次离线报警JSON。

### 开发分支和源
1. 从 `dev/w6-unified-readonly-20261114` 中包含审计报告的提交（`development/w6/CHAT_INDEPENDENT_AUDIT_ISSUE5_20261114.md`）创建 `dev/s1-runtime-w6-20261114`。保持Issue #5有用源码，最小修改，不推倒重建。
2. 复用并核对 SHA 的 S1冻结原包 `AEGIS_S1_LOCAL_ONECLICK_20261113.zip`、W6当前源码（`development/w6/workbench.py`、`evidence_adapter.py`），按实际配置核对能否同时监测BTC/ETH及Trade/Mark；支持几路就如实显示几路，缺配置`NOT_CONFIGURED`，不能虚构双币并发成功。
3. GitHub `main`、`releases/latest.json`、正式`20261113.3`及W8/A6/S1冻结核心不能改。只在开发分支新增S1 runner/adapter、状态契约及必要W6展示代码。

### Work必须实际交付
**A. 有界长期运行生命周期**
- 独立本机S1进程可启动、持续采样、受控停止/重启、记录每轮采样UTC和行情receipt/source/confirm标记、工作状态`STARTING/RUNNING/STALE/BLIND/STOPPED/BLOCKED`、最新心跳、最后成功采样时间、最近失败原因和告警/通知状态。运行至少覆盖**3个完整采样周期**（离线受控回放可用加速时钟，但必须醒目标记）。
- 不改变冻结1分钟检测语义、2%阈值和Trade/Mark确认规则。验证抖动、漏柱、重复bar、重启后的去重与顺序、不连续/未确认输入的失明与恢复，不将历史数据重放为实时行情。
- 状态文件由S1 runner自己原子写入（同目录temp+fsync+replace或等效），W6只读；单writer并发拒绝/租约、进程异常退出后的`STALE/BLIND`检测、损坏文件fail-closed。状态schema给出`mode=SYNTHETIC_REPLAY/REAL_OBSERVED_UNVERIFIED`等明确的数据来源、SHA与schema，不能靠状态里的自报`running=true`判断活跃。
- 手机通知分开`QUEUED/SENT/DELIVERY_UNVERIFIED/DELIVERED_WITH_INDEPENDENT_RECEIPT`；没有真实独立设备到达凭证，**只能`DELIVERY_UNVERIFIED`**。不发送任何未经授权外部推送。

**B. W6页面/API动态接线**
- 保留现有本机`127.0.0.1`、GET-only、403/404/405、防注入与来源分级逻辑。新增`S1_RUNTIME_V1`安全适配器，展示真实心跳与死进程超时，Trade/Mark最新源时间、盲态、告警和通知资格。缺心跳/过期/模式为演练的输入绝不能显示`LIVE_OK`。
- 不允许页面写API、不允许S1进程修改A6/W8账本；五期限`ABSTAIN`、真实W8 admission`DENY`及`ACCOUNT_NOT_VALIDATED`保持。
- 页面展示三种状态：无数据、受控回放、真实采集未验证（在无独立接纳时仍不可称已授权实时）。W6动态更新时可通过浏览器刷新；不要求使用WebSocket或脚本。

**C. 在本轮补上Issue #5的确切独立运行证据**
- 交付**完整可复现**候选源码/固定fixture/哈希、离线一键复跑脚本，不依赖Work私有`/workspace/scratch`路径或用户Windows，支持Chat从同一Git提交重建并在隔离环境直接运行。
- 亲自启动真实localhost HTTP服务器，运行`GET /, /api/status, /style.css`、非法Host、非回环绑定、POST/PUT/PATCH/DELETE、HTML转义及路径/哈希破坏。保存完整请求/响应、进程生命周期、监听IP/端口和exitcode，不能只返回200摘要。
- 独立重跑Issue #5 `7/7`相关测试和S1 frozen `test_restart.py`，必要时A6烟测；保留首轮失败的原始日志和修复说明。
- 新增确定性运行态测试：至少三周期、重启去重、漏行情进入BLIND、恢复、陈旧心跳、缺少设备送达认证、无授权外部GET、恶意状态JSON/重签本地SHA及原子读取失败情形。实际测试给出具体数量和PASS/FAIL。

### 真实访问边界与外部阻断
- 本轮没有授权的OKX真实捕获端/平台可验证接纳时，**不要发真实GET**，交付`SYNTHETIC_REPLAY`三周期持续回放和`REAL_SOURCE_NOT_ADMITTED`；不能用浏览器代理或用户账号绕过限制。
- 若Work具备明确授权的合法只读市场执行端，才在独立预算和源身份证据下进行有界测试；原始HTTP字节/时间/身份必须完整可审计。不能把软件本地模拟心跳伪装成实时市场。
- 不需要老师下载文件、运行Windows或调试手机，不要求他提供账号密钥。真实S1送达/真实W8预测继续如实列出阻断，不可把其可用性作为纯离线开发终止借口。

### 交付/验收
- 开发分支、提交SHA、具体变更diff和关键源码SHA；含`run/simulate/stop`的实际执行命令、全量stdout/stderr/exit、3周期心跳/状态样本、真实localhost HTTP报文、回归测试结果、S1原包与W6源hash、来源说明及无权限状态。
- **必须**提交 `development/s1/WORK_DELIVERY_ISSUE6_FOR_CHAT_AUDIT.md`，逐条`PASS/FAIL/BLOCKED/NOT_TESTED`及证据路径，另附机器可读状态与演练对比表。
- 如某项阻断，继续完成可离线交付的部分而不是只提交BLOCKED。禁止签发假批准、假真实监测、假设备送达。
- Chat收到后独立复跑与审计，PASS才发Issue #7；FAIL则定点修复。未经Chat审计不得改正式发行。

**永久禁令**：`PIT_VALID=0`; `REAL_ACCOUNT_VALIDATED=NO`; `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`; `FORMAL_TRADE_PERMISSION=DENY`; `AUTO_TRADE=PROHIBITED`。

---

**Work交回时必须提供**：`development/s1/WORK_DELIVERY_ISSUE6_FOR_CHAT_AUDIT.md`、开发分支完整提交SHA、真实运行日志和HTTP报文、原始回归结果、声明真实/合成/未授权身份的逐项PASS/FAIL/BLOCKED。随后Chat独立审计。
