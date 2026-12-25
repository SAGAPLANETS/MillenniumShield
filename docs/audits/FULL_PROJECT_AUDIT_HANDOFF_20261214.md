# MillenniumShield Unified 全系统四层端到端 Codex 独立审核总报告（2026-12-14）

> [!NOTE]
> **审计覆盖范围与基线**
> - **审查对象**：全仓库 [p1-unified-integration](file:///H:/MillenniumShield_Unified/p1-unified-integration)（分支 `integration/unified-v1-candidate`，`HEAD = df590abe72642c8e72557d570457d93f2374366e`，工作树干净）＋ 外部签名清单 [RELEASE_MANIFEST_P1_READY.json](file:///H:/MillenniumShield_Unified/MS_UNIFIED_P0_20261205/RELEASE_MANIFEST_P1_READY.json) ＋ 三轮 24h 真实采集归档 ＋ MCSRE 封存目录
> - **审核引擎**：本地 `codex-cli 0.174.0-alpha.17`（`sandbox=read-only`，零文件修改、零外网请求），分 4 个独立架构域完成全量代码级深审，并由 Gemini 逐项源码交叉复核：
>   - Layer 1（Step 01–03 / Bus / 时钟与授权 / 总控脚本）：`session_id = 01a2713f-8e1e-74e1-8141-4fe8c99ce1b7`
>   - Layer 2（Step 04–05 数学 / 预测 / 评分 / 影子账本 / 事件量化）：`session_id = 01a27141-c5c8-79b3-b7e6-6a3b73c67a90`
>   - Layer 3（Step 06–12 / Track C / 原生 C++ 指挥台 / Assembly 总装）：`session_id = 01a27147-2f7e-7912-94e6-7b2b314110ac`
>   - Layer 4（MCSRE 宏观周期 9 模块 + 历史底座 A6/S1/W6/W8 隔离度）：`session_id = 01a27149-6761-7c20-9307-f181aa8f6fcc`
> - **本地离线回归实测**：`RUN.ps1 -Action Test` **49/49 PASS** ＋ `development.macro_cycle.test_mcsre` **10/10 PASS**（合计 **59/59 PASS**）

---

## 一、全系统总裁决（Executive Verdict）

> [!IMPORTANT]
> **一句实话总结全系统现状：**
> 1. **真实交易安全底线完全守住**：四层全扫未发现任何把 `PIT_VALID=0 / STEP05=ABSTAIN / STEP06=WAIT / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED` 绕过成真实下单的路径；MCSRE 与主线保持单向隔离，不会污染主线决策。
> 2. **已真实跑通的部分**：OKX 公开 REST 采集已真跑满 3 轮 24h（SHA-256 与 SQLite 完整性全部通过只读复检），原生 C++ Step 12 指挥台已实现只读展示，64 个冻结核心文件零破坏。
> 3. **真正拖后腿、必须修的硬伤**：Codex 跨越全部 4 层抓出了 **3 项 P0（集中在公开请求许可收口与影子前瞻证据链，不涉及真实下单）** 和 **19 项 P1 实质性代码/数学/统计/风控漏洞**——说明当前系统作为“研究原型骨架”已经成型，但作为“可信实证与准实盘决策工具”，还必须先补齐这些硬伤，**绝不能在带病状态下强行宣称验收通过**。

### 各架构层完成度总览

| 架构层 | 覆盖模块 | 真实完成度评估 | 关键风险等级 |
|---|---|---|---|
| **Layer 1：底座与采集** | `RUN.ps1`、`CHECK_HOST_READY.ps1`、`bus/schema.py`、`collectors/*` | 采集与落盘能跑满 24h，但许可边界未落实到发送点、时钟隔离后恢复接不上、SLO 存在幸存者偏差 | **1 项 P0**（公开 GET 许可门）、**5 项 P1** |
| **Layer 2：数学与预测** | `regime/*`、`forecast/*`（V2/V3、评分、影子账本、事件量化） | 框架齐全，但存在**实时/回填不可区分、4H 钩子把收盘时间当决策点导致踢掉最新 K 线、MR-03 VR 缩放多除 $\sqrt{n}$、MR-01 启动期前视**等硬伤 | **2 项 P0**（前瞻证据链）、**6 项 P1** |
| **Layer 3：风控、纸面与 C++** | `step06–12/*`、原生 C++、`assembly/*` | 只读展示与离线编排成形，但 **Track C 会给保证金不足的网格判 PASS**、纸面编排绕过门禁拒绝、账本撞键静默忽略差异、告警面板 15 分钟后可能漏显持续告警 | **0 项 P0**、**6 项 P1** |
| **Layer 4：MCSRE 与遗产隔离** | `macro_cycle/*`（9 文件）、`a6/s1/w6/w8` | 可继续封存为离线研究基线，与主线单向隔离安全；除已知 3 项实证前置待办外，新增发现**训练标签前视、跨序列按数组下标对齐、默认 CLI 必崩（`KeyError`）** | **0 项 P0**、**5 项 P1**（研究实证阻断） |

---

## 二、分四层审核发现全清单（已源码交叉核验）

### Layer 1：基础设施、采集、总线、时钟与总控（Step 01–03 & Launcher）

#### P0（公开行情外连与预算边界）
- **[L1-P0-1] 实际 HTTP 发送点未强绑定有效许可与预检门**
  - [rest_http_client.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_http_client.py#L26-L105) 仅检查调用方传入的 token 字段，未核实 ledger/撤销状态/槽位消费；[rest_live_permit.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_live_permit.py#L330-L349) 与 [rest_trial.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_trial.py#L171-L192) 在发 GET 前未重验 sustained 预检门，导致预检失效后仍持续烧 GET 预算，直到入库才被隔离。

#### P1
- **[L1-P1-1] 时钟续期覆盖旧证据、隔离后恢复断链、收尾顺序导致 `clock_preflight_verified=false`**：[rest_live_permit.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_live_permit.py#L301-L541)、[rest_trial.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_trial.py#L354-L1085)、[integrated_rest_run.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/assembly/integrated_rest_run.py#L354)（三轮完成报告均因先 `close()` 再验预检而显示 `false`；Day 3 发生 108 次预检刷新失败 = 70 次参考源不足 + 38 次不确定度超限）。
- **[L1-P1-2] SLO 幸存者偏差 + `stderr.log` 路径错位 + 98% READY 数学卡死**：[RUN.ps1](file:///H:/MillenniumShield_Unified/p1-unified-integration/RUN.ps1#L58-L73) 聚合前就剔除了失败/中断轮（如 `efc99280…`、`3d1534c4…`）；[p3_slo_aggregator.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/p3_slo_aggregator.py#L47-L128) 查找的是 `capture_dir/stderr.log`（实际日志在 `background-starts/{grant}.stderr.log`），且按固定 12500 上限算余量、未去重 `run_id`。当前累计 READY `347/368 = 94.29%`，按累计公式后续即使 100% READY 也还需 **682 次检查（约 5.5 天零阻断）** 才能回到 98%。
- **[L1-P1-3] 断网/DNS/5xx 持续烧预算，预算模拟覆盖不了真实 TTL**：[rest_backoff.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_backoff.py#L111) 对非 429 直接放行，无跨轨熔断与恢复探测保留预算。
- **[L1-P1-4] SQLite 封存原子性窗口**：[schema.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/bus/schema.py#L267-L347)、[rest_trial.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/rest_trial.py#L1079-L1089) 先发布 `result.json` 再写校验清单，中途退出可能留下 SLO 放行但 Step 04 拒绝的目录。
- **[L1-P1-5] Dashboard 独立入口未复用签名校验链**：[RUN.ps1](file:///H:/MillenniumShield_Unified/p1-unified-integration/RUN.ps1#L109-L122) 直接启动固定路径 `.exe`，未核对签名清单中的二进制哈希。

#### P2
- [CHECK_HOST_READY.ps1](file:///H:/MillenniumShield_Unified/p1-unified-integration/CHECK_HOST_READY.ps1#L46-L93) 未校验 `w32tm` 退出码、依赖英文报错文本、未检双源差与离散度；同日失败重跑可能撞排他 `.issued` 标记；Step 03 日历为有限期静态表且美债 CSV 固定写死 `21:00Z`。

---

### Layer 2：数学、状态识别、预测、评分与影子账本（Step 04–05）

#### P0（前瞻研究证据链可信度）
- **[L2-P0-1] 影子账本无法区分“实时预登记”与“事后封存回填”**
  - [shadow_forward_ledger.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/shadow_forward_ledger.py#L67-L261) 直接接受调用方传入的 `issued_at`，缺少真实落盘时钟、来源标记与外部见证；[p3_slo_aggregator.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/collectors/p3_slo_aggregator.py#L217-L248) 通过 `RUN.ps1 -Action Status` 走同一接口事后回填历史签发点，导致现有账本记录无法独立证明预测确实先于真值。
- **[L2-P0-2] 实时 4H 钩子把参考 K 线收盘时刻当成决策时间（已源码实证）**
  - [paper_closed_loop_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/assembly/paper_closed_loop_v2.py#L562-L610) 先用当前时刻拉 K 线，再取 `issue_ts = bars_1h[-1]['close_at']` 传给 Slim 重查。实盘 REST 场景下 K 线必然在 `close_at` 之后才收到，重查会把这根最新 K 线排除，导致 Slim 拿更早一根价格出预测，而纸面网格仍用最新收盘价、结算却按 `issue_ts + 4H/24H`，参考基准直接分叉！

#### P1
- **[L2-P1-1] 结算真值未锁定交易所/周期/修订版本且默认不强校验因果时间**：[shadow_forward_ledger.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/shadow_forward_ledger.py#L37-L298)、[slim_step05_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/slim_step05_v2.py#L126-L149)。
- **[L2-P1-2] 配对评分可比较不同真值，且 CRPS 实际评的是高斯代理分布**：[slim_step05_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/slim_step05_v2.py#L189-L231) 仅按 `(issued_at, model)` 配对（同键覆盖），且把 P50 当均值、P10–P90 反推标准差去评正态 CRPS。
- **[L2-P1-3] DM 显著性推断不足以支持优势结论**：默认 `hac_lag=0` 忽略 4H/24H 重叠样本自相关，未做小样本与多重比较校正；且当前四组 **Brier Skill 均为负**。
- **[L2-P1-4] MR-03 方差比（VR）显著性多除 $\sqrt{n}$ + OU 平稳标签偏强**：[regime_math_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/regime/regime_math_v2.py#L304-L464) 把含 $n$ 的稳健方差当 VR 方差，导致 $|z|$ 缩小 $\sqrt{n}$（50 笔实测 `-0.021176` vs 正确值 `-0.149736`）；对已吸收当期价格的 Kalman 残差直接套固定 DF 临界值。
- **[L2-P1-5] Step 05 V3 窗口按条数硬算且衍生品无新鲜度门槛**：[slim_step05_flow_v3.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/slim_step05_flow_v3.py#L67-L286) 任意过期的预测资金费率都会阻断回退到更新的已结算费率；`abstain_recommended` 未拦截入账。
- **[L2-P1-6] 外部事件量化器存在 `bool("false") == True` 与自报参数开启漏洞**：[external_event_quantifier.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/external_event_quantifier.py#L221-L484)。

#### P2
- **MR-01 EWMA 启动期前视**：[regime_math_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/regime/regime_math_v2.py#L114-L176) 首笔收益给索引 0 和 1 播种方差，第 2 个观测参与自身一步预测方差。
- **加权分位数未合并重复支持点**：[path_scoring_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/forecast/path_scoring_v2.py#L46-L86) 交换相同支持点权重顺序会改变 P50（实测 `2.5` → `0`）。
- 离线校准允许相邻窗口，未严格落实至少一个预测期的隔离（embargo）。

---

### Layer 3：路由、风控、纸面闭环、告警与原生 C++ 指挥台（Step 06–12 & Assembly）

#### P0
- **未发现**（无任何把正式 `DENY / WAIT / PROHIBITED` 转为真实下单的路径）。

#### P1
- **[L3-P1-1] Track C 会给“保证金不足、根本开不出单”的网格判 `PASS_SURVIVES_STRESS`（已源码实证）**
  - [track_c_stress.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step08/track_c_stress.py#L458-L465) 计算了初始保证金却**完全没放进 `verdict` 判定**（实测钱包 `1,500 USDT`、3x 杠杆，需初始保证金 `3,000 USDT` 仍判 `PASS_SURVIVES_STRESS`）；同时 `CROSS`/`ISOLATED` 共用钱包公式、反向减仓漏记已实现盈亏、资金费拿终点名义价值乘次数估算。
- **[L3-P1-2] 纸面编排绕过 Step 06 拒绝结果，且把超档杠杆失败/`EXIT_NOW` 降级成存活（已源码实证）**
  - [paper_closed_loop_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/assembly/paper_closed_loop_v2.py#L430-L625) 仅检查 `liquidated`，忽略 Track C 的 `leverage_exceeds_tier` 与 `EXIT_NOW`；[p3_conditional_unlock_gate.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step06/p3_conditional_unlock_gate.py#L48-L61) 接受未绑定来源的字典，甚至 `+inf` 的 skill 也能过正值检查。
- **[L3-P1-3] 纸面账本撞键静默忽略差异，报告与入库内容可不一致**
  - [paper_closed_loop_v2.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/assembly/paper_closed_loop_v2.py#L129-L178) 同键写入时直接返回旧哈希不比对 payload，报告却汇总本次新算值；链校验未覆盖摘要列。
- **[L3-P1-4] Step 10 告警与指挥台门禁分叉、持续告警 15 分钟后可能“隐身”**
  - [rest_alert_monitor.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step10/rest_alert_monitor.py#L75-L537) 持续告警只在状态翻转时写事件，面板却按 15 分钟事件年龄过滤，导致告警仍活跃却显示 `MONITORING`；[ws_connector.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step10/ws_connector.py#L195-L210) 研究模式仍可进公开 WSS 连接分支。
- **[L3-P1-5] 原生 C++ Step 11/12 进程启动与 JSON 解码信任链未闭合**
  - [development/step11/native.cpp](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step11/native.cpp#L139-L418) 启动 Python 时继承环境变量与用户 site；[development/step12/snapshot.cpp](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/step12/snapshot.cpp#L219-L475) 仅验哈希外形和轨道数，未知 gate 值配 6 条轨道也能通过解码。

#### P2
- 五动作语义在 Track C（`STOP_ADD/EXIT_NOW/EXIT_REARM`）与纸面回放（`PAUSE/FLATTEN/CIRCUIT_BREAK`）间分裂；离线总装把 Step 11/12 `NOT_IMPLEMENTED` 汇总成 `COMPLETED_OFFLINE`；Guardian 原生告警按告警码去重可能漏弹后续时隙。

---

### Layer 4：MCSRE 宏观引擎（9 文件）与历史底座（A6/S1/W6/W8）隔离审计

#### 隔离度与遗产定位
- **MCSRE 严格单向隔离**：只读复用 Bus/日历/Regime/评分，**零反向导入**，主线 Step 05/06/08/11 完全不消费其输出。
- **历史底座现状**：`A6` 仍是 Step 08/11 合成权益活依赖；`W6` 仍为离线装配提供只读界面；`S1`/`W8` 真实模式均硬拒绝，仅保留历史封存包和离线契约。

#### P1（正式实证阻断项，共 5 项 = 原登记 2 项 + Codex 新查出 3 项）
1. **（已登记）`effective_available_at` 丢失**：导入把 `available_at` 写成接收时刻，回放更早决策点可能提前可见（[engine.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/engine.py#L109)、[data_governance.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/data_governance.py#L545)）。
2. **（已登记）基准评分真值未逐行绑定**，且候选胜出逻辑仍只比较 M0 截距（[experiments.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/experiments.py#L264-L867)）。
3. **（新增）滚动训练标签仍有前视**：标签端点从全局 `as_of` 最新可见修订取值，而训练折只按 `target_maturity_utc` 放行，迟到/修订价格可渗入更早训练折（[experiments.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/experiments.py#L123-L727)）。
4. **（新增）研究来源校验缺口**：本地 Bus 验证未固定捕获库身份或校验 `price_basis`；地缘模块信任调用方真值与来源枚举（[data_governance.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/data_governance.py#L494-L522)、[theory_modules.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/theory_modules.py#L550)）。
5. **（新增）跨序列统计按数组下标对齐而非按可用日期对齐**：黄金相关性、CPI 平减与跨资产传染在异频/缺期/修订数据下会产生失真（[theory_modules.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/theory_modules.py#L267-L289)、[cycle_dynamics.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/cycle_dynamics.py#L387-L399)）。

#### P2
- **（已登记）旧周期口径未统一**（[theory_modules.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/theory_modules.py#L181) 仍称独立周期）。
- **（新增，已源码实证）默认 CLI 运行必崩**：[engine.py](file:///H:/MillenniumShield_Unified/p1-unified-integration/development/macro_cycle/engine.py#L414-L424) 读取不存在的 `report['hypothesis_registry']['evaluations']`（实际键名为 `evaluations_as_of`），且若指定 `--out` 会先覆写文件再抛 `KeyError`。

---

## 三、全局最高优先级整改路线图（不触碰冻结核心文件）

> [!CAUTION]
> **冻结清单口径提醒（Codex Layer 3 特别提示）**：仓内 `source-integrity.json` 含 **79 项**（其中 64 项绝对不变 + 15 项 FCR 授权差异）。任何补丁必须先核对两份清单并集，**绝不触碰 64 个冻结不变文件**。

### 第一波：立即可修（堵住最致命的实战与实证失真，强烈推荐在开 Day 4 前修掉）
1. **修 Track C 网格爆仓压测（最直接保护你自己的钱）**：把 `initial_margin > wallet_balance` 纳入硬 `FAIL`，补上减仓已实现盈亏与逐结算点资金费，别让压测工具给开不出的高危网格亮绿灯。
2. **修 4H 实时钩子 + 影子账本证据链**：把“实时预登记账本”与“事后回填账本”彻底拆分；修复 `paper_closed_loop_v2.py` 把最新 K 线 `close_at` 当 `as_of` 导致踢掉最新 K 线的 Bug；修复 `RUN.ps1 -Action Status` 既写库又过滤失败轮的幸存者偏差（以及 `stderr.log` 路径）。
3. **修数学硬 Bug + 补全回归入口**：修 `regime_math_v2.py` 的 MR-03 VR $\sqrt{n}$ 缩放与 MR-01 启动期前视、修 `external_event_quantifier.py` 的 `bool("false")`、修 `path_scoring_v2.py` 重复支持点分位数；把 `test_mcsre` 与 `test_rest_clock` 补进 `RUN.ps1 -Action Test`。
4. **治本时钟飘移**：开 Day 4 前把主机 NTP 源从 `ntp.aliyun.com` 切到 `time.cloudflare.com,0x9 time.nist.gov,0x9`，并统一主机体检与运行预检阈值、明确 7 天 SLO 滚动窗口口径。

### 第二波：准备上 Linux 云服务器 / 合作对接时做
5. 抽离 `RUN.ps1` / `CHECK_HOST_READY.ps1` 的 Windows 硬耦合（运行目录配置化、Linux `chronyc/timedatectl` 替代 `w32tm`、REST 权限收口到发送点、跨轨断网熔断）。
6. 统一 Step 10 告警与 Step 12 指挥台实时门禁（修 15 分钟持续告警隐身、校验 Dashboard 二进制签名）。

### 第三波：继续封存不动，等主线跑稳再开
7. **MCSRE 保持 `OFFLINE_RESEARCH_ONLY` 封存**：记下 Codex 新增的 3 项 P1 实证前置待办 + 1 项 CLI 崩溃，未来真正申请外部宏观数据源前统一整改；
8. **全线安全红线不动**：`PIT_VALID=0 / STEP05=ABSTAIN / STEP06=WAIT / DENY / PROHIBITED`。
