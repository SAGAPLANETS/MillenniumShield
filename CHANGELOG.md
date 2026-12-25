# 千禧年之盾（MillenniumShield Unified）开发者日志

## 作者的话（2026-12-24）

本身我也没想到会做出这个程序，一开始只是想着玩玩的。毕竟平日里打游戏一直是花钱，各种《鸣潮》吃大小保底、648 早就看不到头，自己家里也暂时没多少闲钱，只能想办法挣点外快。后来想着想着，与其白白打水漂，要不干脆用自己学到的地理学和金融学知识，试着真正做点东西？

想到去做之后，前期确实原地打转了很久，尤其是自己对 AI 领域也并不熟悉。后面正好等到了 neon 模型出来，才把这个怪圈破了，至少能把整套东西完整地走下去。

当然，这个只是 1.0，后面还有一直到 4.0 的东西。一个人的能力也有限，一点点来吧。

---

## 工程版本记录（基于真实提交与封箱证据）

> 所有 1.0 里程碑均在安全门全锁定前提下完成：`PIT_VALID=0` · `STEP05_REAL_FORECAST=ABSTAIN` · `STEP06_REAL_ROUTE=WAIT` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`。

---

## `[v1.1.0]` — 2026-12-25 · 本地 Web 指挥中心重构与 Linux 单机部署包

> 本版本在保持原版开发库零改动及安全门全锁定（`AUTO_TRADE=PROHIBITED`、仅公开只读行情、无交易私钥）前提下，完成平台级架构重构与可移植 Linux 交付包制作。

### 核心新增与重构
- **Web 指挥中心（8 大页面）**：基于 Django 5.2 + SQLite（本地）/ PostgreSQL（生产）构建总览仪表盘、行情中心、概率分析、风控中心、告警中心、研究中心、知识中心、系统管理 8 个页面（桌面与移动端适配，默认本机只读预览 `Start.cmd` → `http://127.0.0.1:8797/`）。
- **单机管理员安全加固**：管理入口 `Admin.cmd`（`http://127.0.0.1:8798/`）内置独立 `owner` 密码校验、**TOTP 双重认证（`django-otp`）**与 8 个一次性恢复码，敏感操作二次验证；生产模式强制 `DEBUG=False`、HTTPS/HSTS/Strict Cookie 与 `MS_SECRET >= 50` 字符。
- **四个独立后台服务进程**：
  - `collector`：受限额（`12,500/24H`）公开 OKX 行情采集器，生产启动强校验 Linux 平台、NTP/chrony 时钟偏差（`<= 250ms`）与 Ed25519 发布签名；
  - `monitor`：状态转换告警与恢复监测；
  - `research`：BTC/ETH 四类离线研究任务（概率分析、滚动评分、网格路径模拟、宏观/逆趋势）；
  - `telegram`：只读私聊双向机器人（`/status` `/price` `/risk` `/prob` `/alert` `/report`），默认关闭（`MS_TELEGRAM_ENABLED=0`）。
- **分层历史数据迁移与可校验打包**：完整迁移 `1,059,797` 条历史 K 线与 `40,087` 条其他观测（`market-history.jsonl.gz` + `MillenniumShield-linux.zip` + `SHA256SUMS.txt` 随 Release `v1.1.0` 附件发布），并完整内置 10 卷可证伪研究知识库与可复现统计脚本。
- **Linux 生产部署体系**：新增 `deploy/`（systemd 模板单元 `shield@.service`、Caddyfile、准备/切换/备份脚本与完整部署手册 `deploy/README.md`）。

### 验收与边界说明
- **全量离线测试通过**：新版平台测试 **`26/26 OK`** + 旧版核心回归测试 **`203/203 OK`**（合计 **`229/229 OK`**，Django `check` 零告警）。
- **上线前状态声明**：当前尚未连接 VPS；真实行情采集、Telegram 实发、生产签名及连续 7 天生产运行验收保留至 VPS 上线阶段完成。

---

## `[v1.0.0]` — 2026-12-24 · 7/7 连续实采收官与 1.0 正式归档

### 里程碑达成
- **Day 7（`8857b4b9...`）自动原子封箱**：`2026-12-24 06:44:49 BJT` 满额完成 24 小时实采（`stop_reason = DURATION_LIMIT`），锁定 `49,588` 个原始凭证文件，数据库 `PRAGMA integrity_check = ok`、`collection_gaps = 0`；完整记录 `2026-12-23 04:00~06:00` 轧空回吐及 `21:30` 美国 11 月核心 PCE（`+3.4%`）实战。
- **7/7 结项总账归档**：累计完成 7 个满额 24H 实采周期（`167.96h`），共采集 `28,723` 根闭合 K 线、`32,085` 条快照、`4,134` 条衍生品数据，0 崩溃 / 0 时钟断层退出，最低预算余量 `33.13%`（Days 4–7 连续 4 天均具备原子封条 `SEALED.json`，`Step04 READY` 平均 `99.39%`；早期 Day 3 为 `86.07%`，7 天聚合 `97.20%`，诚实记为 `SLO_7D_IN_PROGRESS` 不放水）。
- **PyCharm 整洁成品包与 GitHub `v1.0.0` 发布**：整理独立纯净目录 `MillenniumShield_v1_0`，新增 `run.py`、`barrier_calc.py`、`alert_replay.py`、`closeout_viewer.py` 快捷入口，对外发布至 `SAGAPLANETS/MillenniumShield`（原开发库 `MillenniumShield-Updates` 保持私有隔离，机主个人推送模块 100% 物理隔离在仓库外）。

---

## `2026-12-23` · Step 10 全凭证 `TRADE/MARK` 偏离信号与 Codex 三轮复审闭环

- **`7a69425`** — 新增零额外网络请求（`NEW_GETS=0`）的 `BASIS_DISLOCATION` 信号：直接复用 `step02.sqlite` 中的 `TRADE` 与 `MARK` 快照，按实采 99% 分位分布标定单次极端偏离（`±12 bps`）与连续 3 次持续偏离（`±4.5 bps`）。
- **`e12172e` / `4ded13c` / `7156931`** — 邀请本地 Codex 执行三轮只读独立代码审查，彻底闭环全部 2 项 P1 与 3 项 P2 问题：
  1. `TRADE` / `MARK` 分轨按 10 分钟窗口查询并全部走完整 `Capture.verify()` 加密回执与 `causal_time_records` 资格核验，`record_key` 在验证成功后才登记去重（支持回退到合法旧修订）；
  2. 为 `1m / 1H / Funding / Basis` 拆分各自独立的 `signal_timestamps` 水位，并在 `BEGIN IMMEDIATE` 事务内为 `episodes` 表平滑迁移 `clock_version = 2`；
  3. 用有界精确 DP 替换贪心时间配对（第一目标最大化配对数，第二目标最小化总时间偏差 `|t - m|`）；
  4. 严格校准文案为「永续成交价相对标记价偏离（非独立现货基差，无交易指令）」。
- **验收与重签**：Step 10 单元 + Step 10/12 集成 `23/23 OK`，全量回归 `109/109 OK`，重签 Ed25519 发布清单 `MS-UNIFIED-BASIS-SEALED-20261223`（64 个原始冻结核心零改动）。
- **多年官方研究库落盘（仓库外）**：完成 `okx_multiyear_2017_2026.sqlite`（`154.19 MB` / `1,034,942` 行官方真实数据，含 BTC/ETH 9 年现货 + 7.1 年永续、SOL 6 年、黄金 XAU / 白银 XAG、MARK/INDEX 全周期与美国财政部 10 年每日收益率曲线）。

---

## `2026-12-21` · Step 10 全天候微观告警升级 & 因果条件概率库

- **`beec6e9`** — 升级 `development/step10/rest_alert_monitor.py`：在保留零网络审计锁前提下，新增全天候 `LIQUIDITY_SWEEP_TRAP`（天地针/流动性扫盘）、`FUNDING_CROWDING`（负费率逼空 / 正费率过热）与 `DEAD_WATER_BREAKOUT`（死水压缩后破位）只读告警。
- **`777e65c`** — 新增 `development/forecast/barrier_probability.py` 及其测试套件（`6/6 OK`）：纯 Python 标准库、零网络、严格因果，提供条件一触概率（独立非重叠块 Wilson 95% CI + 反射原理 GBM）、波动率分位分布、安全区间求解与宏观事件窗口（PCE/CPI/FOMC）原生集成。

---

## `2026-12-14 ~ 2026-12-19` · Codex 多轮深度审计修复与 Days 4–6 原子封箱实采

- **`f22b6f0`** — 完成 Wave 1–4 审计修复：发送闸门、Track C 初始保证金与已实现盈亏核算、4H 时钟锚点、诚实 SLO 聚合、活动告警防驱逐与核心数学缺陷修复。
- **`7da4311`** — 修复实采请求授权绑定并引入原子封箱机制（`SEALED.json` + `SHA256SUMS.txt` + WAL 强制落盘检查）。
- **`7835413`** — 加固 Step 11/12 原生信任链、流水线覆盖率、1× 期限隔离（Embargo）与宏观日历元数据。
- **实采推进**：先后完成 **Day 4（`b596f736`）**、**Day 5（`11218b4e`，`Step04 READY = 100.00%`）** 与 **Day 6（`ff980184`，完整捕获周日夜间急拉画门）** 满额 24H 原子封箱；同时攻克 Windows NTP `MaxAllowedPhaseOffset` 时钟阶跃断层问题并沉淀标准运维手册。

---

## `2026-12-09 ~ 2026-12-10` · 离线宏观周期与系统性风险引擎（MCSRE 封箱）

- **`3d84b92` / `f64e47a` / `ede2b78` / `a515b8` / `df590ab`** — 落地并完成三轮审计封箱 `development/macro_cycle/`（9 个封箱文件）：涵盖 6 大宏观周期理论模块（A–F）、H02–H07 假说注册表、单边因果滤波器、7 期限状态描述引擎、危机回溯测试与 1-to-1 Bus/PIT/Ledger 行绑定，全程离线零联网、防伪造审计闭环。
- **实采推进**：完成 **Day 2（`b96c6f0f`）** 与 **Day 3（`58f57f20`）** 满额 24H 实采。

---

## `2026-12-06 ~ 2026-12-08` · 12 步纸面闭环、SLO 聚合器与 Day 1 首航

- **`b9fce9d` / `78e054b` / `4bb5fdc`** — 优化 24H 请求预算（~8,400 / 12,500 GETs）、落地 `CHECK_HOST_READY.ps1` 主机预检、`START_UNIFIED_SUSTAINED.ps1` 统一启动器、Track C 压力沙箱、Shadow Forward Ledger 与时钟锚点滑动刷新；完成 **Day 1（`d247935d`）** 首个满额 24H 实采。
- **`47e8f8b` / `fc3d3e0` / `846d604` / `acbcaac` / `2ad776b` / `9d04220` / `e41a458`** — 完成 MR-01..MR-05 数学修复、Step 03 官方宏观日历与美债 CSV 解析器、Q-13 七日 SLO 聚合器、Q-15 Step 06 条件解锁门（默认闭锁）、Step 01–12 纸面闭环运行器、`SLIM_STEP05_FLOW_V3` 微观结构流预测器（仅影子账本对比）及 `RUN.ps1` 统一总控入口。

---

## `2026-12-05` · 统一底座、Bus V5 因果时间表与 Ed25519 发布签名锚点

- **`b74f49e` / `1c1e3bf` / `4571742`** — 落地 FCR-1/2/3：受控 HTTP 客户端（含预算退避）、Bus V5 `causal_time_records` 因果可用时间表与 Windows SQLite 句柄/符号链接拒绝加固。
- **`aefc373` / `965b3e2` / `e6ad5a4` / `8e187a2`** — 打通 Step 10 → Step 12 原生 C++ 实采视图解码、注册 BTC/ETH/SOL/XAUT 四资产数据契约、落地纯标准库 RFC 8032 **Ed25519 发布清单信任锚点**，并冻结 64 个历史核心文件 SHA256 指纹。
