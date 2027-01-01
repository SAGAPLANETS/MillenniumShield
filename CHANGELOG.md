# 千禧年之盾（MillenniumShield Unified）开发者日志

## 作者的话（2026-12-24）

本身我也没想到会做出这个程序，一开始只是想着玩玩的。毕竟平日里打游戏一直是花钱，各种《鸣潮》吃大小保底、648 早就看不到头，自己家里也暂时没多少闲钱，只能想办法挣点外快。后来想着想着，与其白白打水漂，要不干脆用自己学到的地理学和金融学知识，试着真正做点东西？

想到去做之后，前期确实原地打转了很久，尤其是自己对 AI 领域也并不熟悉。后面正好等到了 neon 模型出来，才把这个怪圈破了，至少能把整套东西完整地走下去。

当然，这个只是 1.0，后面还有一直到 4.0 的东西。一个人的能力也有限，一点点来吧。

---

## 工程版本记录（基于真实提交与封箱证据）

> 从 `v1.0` 到 `v1.6` 的各版本均在安全门全锁定前提下完成：`PIT_VALID=0` · `STEP05_REAL_FORECAST=ABSTAIN` · `STEP06_REAL_ROUTE=WAIT` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`。

### v1.0 → v1.6 演进速览

| 版本 | 每次核心改进 | 回归通过 |
| :--- | :--- | :---: |
| [`v1.0.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.0.0) | 7×24 连续实采归档、Bus V5 因果时间表、12 步纸面研究流水线、Ed25519 签名锚点、10 卷可证伪金融知识库 | 203 |
| [`v1.1.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.1.0) | Django 5.2 八页面 Web 指挥中心 + 4 后台服务、TOTP 双重认证、分层数据迁移包与 Linux 原生部署体系 | 229 |
| [`v1.1.1`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.1.1) | 第一期「风险驾驶舱」UI、K 线预警线、双边先触赛跑、回测权益图、Podman Compose 容器化与小数张网格回测 | 260 |
| [`v1.2.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.2.0) | 云端 7×24 三档 Bark 急涨急跌与基差偏离看门狗（`workers/bark.py` + Podman `bark` Profile） | 267 |
| [`v1.3.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.3.0) | 暗黑/浅色主题、简中/英语/日语三语界面、折叠品种栏、72H 宏观日历、Bark 面板与交互式网格生存沙盘 | 285 |
| [`v1.4.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.4.0) | 总览页只读「盾牌综合研判」（五态情景 + 依据）与繁體中文（`zh-Hant`）完整四语覆盖 | 297 |
| [`v1.5.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.0) | 双尺度「市场天气预报」（24H–72H vs 7D–30D）与风控中心短时/长周期网格参考草稿及一键填沙盘 | 307 |
| [`v1.5.1`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.1) | 浏览器零刷新六大金融时区切换（北京/东京/纽约/洛杉矶/伦敦/UTC），自动联动语言并适配夏冬令时 | 314 |
| [`v1.5.2`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.2) | 三道实战风控哨兵（期权/假期/季末非数据异常窗口、现货托底防逼空、事件落地反抽预警）与 Podman 安全原地升级工具 | 321 |
| [`v1.6.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.0) | 总览页与风控区置顶「大白话结论卡 + 网格生存红线」（直出 `MA7/MA25` 数值、30 天极值与风险原因），修正半点事件边界 | 322 |
| [`v1.6.1`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.1) | 严格五门倾向研判与失效线、1H 放量异动倍数、24H 灰/红双点分位条（4H 前 vs 当前）、自动三道观察线与情景分支及 1–4H / 24H / 7–30D 三档节奏条 | 324 |
| [`v1.6.2`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.2) | 15m 盘中脉冲（放量探低缩量收回/放量冲高缩量回落）、资金费率 1H 变化斜率预警与 4H/日线收盘倒计时徽章 | **325** |

---

## [v1.6.2](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.2) · 15m 盘中脉冲、1H 费率斜率与收盘倒计时

- 新增 **15m 盘中脉冲检测**：实时监测最近 4 根闭合 15m 线，识别「放量探低后缩量收回」与「放量冲高后缩量回落」，无需等待整点 1H 收盘即可在顶部研判卡亮出。
- 新增 **资金费率 1H 变化斜率**：总览底牌条资金费率旁显示 1 小时变化值；低位加速转负或高位加速走高时自动提示警惕空头回补急抽 / 多杀多回调。
- 新增 **4H / 日线收盘倒计时徽章**（临近收盘自动琥珀高亮），配合实时模式 60 秒自动刷新。
- 完整覆盖简中 / 繁中 / English / 日本語四语界面，零新增数据库迁移、零新增外部数据源、`compose.yaml` 无变化，沿用原 Ed25519 发布公钥。
- 325 项回归测试全部通过，其中平台与界面 122 项，旧版核心 203 项。[查看完整差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.6.1...v1.6.2)

---

## [v1.6.1](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.1) · 严格五门倾向研判、1H 放量异动与三道观察线

- 总览页顶部大白话卡新增 **严格五门倾向研判 + 可证伪失效线**：对「观望禁区 / 忌低位追空小心急弹 / 忌高位追多小心回踩 / 顺势回踩关注 / 顺势反抽遇阻关注」实施五重硬门与高危一票否决（放量 `≥ 5×` 破位、薄盘窗口、大事件、极位与费率拥挤均强制拦截），并绑定箱体失效观察线。

- 总览页顶部结论卡新增 **1H 放量异动检测**（自动对比前一小时与近 24H 均值成交量倍数及小时振幅，`≥ 3×` 自动警示，并在缺乏同步 OI / 主动买卖盘数据时严谨声明不单独归因清算/逼空）。
- 24H 区间分位条升级为 **灰点（4H 前）+ 红点（当前）双点对比条**，并附 4H 涨跌幅，直观呈现箱体中位到极低/极高位的位移。
- 新增 **自动三道观察线 + 三行情景分支**（基于近 20H 原震荡箱体与近 4H 破位状态，自动标出低点/高点观察线与原箱体上下沿）及 **1–4H / 24H / 7–30D 三档节奏速览**。
- 完整覆盖简中 / 繁中 / English / 日本語四语界面，零新增数据库迁移、零新增外部数据源、`compose.yaml` 无变化，沿用原 Ed25519 发布公钥。
- 324 项回归测试全部通过，其中平台与界面 121 项，旧版核心 203 项。[查看完整差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.6.0...v1.6.1)

---

## [v1.6.0](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.6.0) · 总览置顶大白话结论卡与网格生存红线

- 总览页顶部与风控中心草稿区新增高对比度「大白话结论卡 + 网格生存红线」：直接亮出中期均线 `MA7 / MA25` 具体数值与方向、近 30 天箱体上下沿、永续贴水逼空、事件落地反抽及薄盘窗口等带数字依据，无需展开折叠框。
- 依据 Codex 审阅建议修正 `post_event_rebound` 边界：按 1H 闭合时间划分事件前基准，解决 CPI/PCE 半点发布跨柱问题，并将事件前最小闭合样本由 3 根收紧至 6 根。
- 完整覆盖简中 / 繁中 / English / 日本語四语界面，无新增数据库迁移或外部依赖，`compose.yaml` 无变化，沿用原 Ed25519 发布公钥。
- 322 项回归测试全部通过，其中平台与界面 119 项，旧版核心 203 项。[查看完整差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.5.2...v1.6.0)

---

## [v1.5.2](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.2) · 实战风控三道哨兵与安全原地升级

- 新增非数据异常日历窗口自动识别（月度/季末期权到期、欧美假期薄盘、季末/年末收盘），总览横幅区分「宏观数据」与「结构性窗口」标签；命中时风控中心短时网格草稿自动放宽区间 1.25× 并下调杠杆 1 档。
- 盾牌综合研判新增「现货托底 / 防逼空（`spot_squeeze`）」哨兵，在价格走强且永续贴水、费率偏低时提示警惕慢磨逼空，并阻止短时网格草稿生成激进窄顶做空区间。
- 短时天气卡片新增事件落地反抽预警（`post_event_rebound`）：`FOMC / CPI / PCE` 事件落地后 1–4 小时若未破前 12H 低点且收回中位，自动提示警惕反抽。
- 内置 `scripts/upgrade_podman.py` 与 Podman 安全原地升级流程，保留原部署的 `.env`、`.podman/` 与定制 `compose.yaml`。
- 完整覆盖简体中文、繁體中文、English 与日本語四语界面，无新增数据库迁移或外部依赖，沿用原 Ed25519 发布公钥。
- 321 项回归测试全部通过，其中平台与界面 118 项，旧版核心 203 项。[查看完整差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.5.1...v1.5.2)

---

## [v1.5.1](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.1) · 金融时区切换

- 支持北京、东京、纽约、洛杉矶、伦敦和 UTC 六个显示时区。默认跟随界面语言，手动选择保存在当前浏览器。
- 切换时无需刷新。顶栏时钟、行情截止时间、宏观日历、Bark、告警、研究和管理记录同步显示当地时间。K 线图保留缩放，提示框标明夏冬令时对应的 UTC 偏移。
- 时间换算由浏览器完成。接口、UTC 批次封存、Telegram 日报发送时间和交易限制不变。无需新增数据库迁移、环境变量或运行时依赖。
- 314 项回归测试通过，其中平台与界面 111 项，旧版核心 203 项。[查看完整差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.5.0...v1.5.1)

---

## [v1.5.0](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.5.0) · 双尺度市场天气与网格草稿

- 总览页增加 24H–72H 短时天气和 7D–30D 中长展望，展示两个尺度的共振、背离和风险差异。行情不足时单独降级。
- 风控中心增加短时与长周期网格草稿，可一键更新沙盘与压力测算。保留研究中心小数张支持。
- 修复概率分析的宏观窗口枚举显示，支持简体中文、繁體中文、英语和日语。没有新增数据库迁移或外部依赖。
- 全量回归通过 307 项，包括平台与界面 104 项和旧版核心 203 项。

---

## [v1.4.0](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.4.0) · 盾牌综合研判与繁體中文

- 总览页新增只读「盾牌综合研判」，按趋势、24 小时位置、资金费率、永续基差和未来 72 小时宏观事件展示五种情景及依据。保留正式预测弃权和禁止自动交易的限制。
- 区间分位条和研判卡共用 25% 与 75% 分界。非实时行情单独标注，缺少分位时不判定方向共振。
- 增加繁體中文（`zh-Hant`），覆盖登录、图表、风控沙盘、研究结果、告警和管理日志。界面默认简体中文，保存的记录、表单值和知识库原文章节不变。
- 通过 94 项平台及界面测试、203 项旧版核心测试。无新增迁移，沿用现有部署配置和签名公钥。

---

## [v1.3.0](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.3.0) — 2026-12-29 · 三语指挥中心与交互式网格沙盘

### 新增

- 登录页和 8 个 Web 页面支持简体中文、英语和日语。语言选择会保留当前页面与筛选条件，浏览器记住语言和深浅主题偏好。
- 总览按品种显示价格、24 小时涨跌幅和迷你走势。下拉框可直接切换品种，展开面板可查看全部行情卡片。
- 总览展示未来 72 小时内的日历事件及倒计时。总览和告警中心可查看 Bark 最近轮询时间、各周期价格变动、基差和行情完整性。
- 风控中心增加交互式网格沙盘。调整方向、价格区间、杠杆和保证金，即可查看清算缓冲、距最近边界的距离及名义价值。沙盘在浏览器内计算，不连接账户。

### 修复

- 补齐市场局面、采集预检、研究结果、告警与投递历史、管理日志及表单错误的英日文显示。研究 JSON 和历史消息仅翻译展示副本，保留原始记录。
- 修复 K 线提示、24 小时高低点、目标价标线与权益曲线图例混用语言的问题。知识库目录随界面切换，章节正文保留简体中文。
- 修复中等宽度下行情卡片横向滚动、窄屏选择框显示和图表切换主题时的渲染问题。
- Bark 断联与恢复测试改用模拟 BTC 行情，避免真实价格波动干扰 ETH 断联断言。生产告警逻辑保持不变。

### 升级与验证

- 从 v1.2.0 升级无需新增数据库迁移。保留既有配置及数据，沿用原 Ed25519 公钥。自动交易继续禁用，`AUTO_TRADE=PROHIBITED`。
- [全量回归](scripts/regression.py) 通过 285 项，包括平台测试 82 项和核心测试 203 项。另用 Chromium 对英语和日语各检查 8 个页面、6 种宽度和 2 种主题。
- [下载签名部署包与校验文件](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.3.0) · [查看与 v1.2.0 的差异](https://github.com/SAGAPLANETS/MillenniumShield/compare/v1.2.0...v1.3.0)

---

## `[v1.2.0]` — 2026-12-28 · 云端 7×24 三档 Bark 急涨急跌警报与 Podman `bark` Profile

> 本版本将原本运行在本机 Windows 的 3 档急涨急跌与基差偏离 Bark 守护完整容器化并集成进平台，彻底解决本地电脑休眠导致的监控中断问题；默认关闭、零个人凭据入库，经隔离环境 **`267 / 267`** 全量回归与原 Ed25519 公钥（`bf3418e4...35001`）签名验签通过。

### 核心新增
- **新增第 5 个独立后台进程 `workers/bark.py`（默认关闭，仅公开只读 OKX 行情）**：
  - 15 秒并行轮询 OKX 公开盘口（`ETH-USDT-SWAP`、`BTC-USDT-SWAP`），零交易所账户接口、零交易私钥；
  - 完整保留 **3 档分级急警报**：1m / 5m / 15m / 1H / 4H 涨跌与振幅触发，1 档轻微提示（1 次）、2 档较严重预警（2 次，音量可配）、3 档急涨急跌红警（3 次重要告警）；
  - **升档与方向反转无视冷却**：`1→2→3` 升档及 `UP↔DN` 反转即时穿透冷却；
  - **纯基差偏离独立归因**：单独触发永续升水/贴水时明确标注「永续升水偏离 / 永续贴水偏离」，不误报为急涨/急跌；
  - **三轨零延迟异常过滤**：交叉校验永续、现货与标记价及 1m 成交额，拦截单轨毛刺误报；
  - **可选保命预警线（`MS_BARK_PRICE_LINES`）**：支持 `ETH>=1650:防守线,BTC<=45000@mark:下沿` 格式，边沿触发 + `0.15%` 回滞复位，无视波动冷却直达三档；
  - **断联/恢复与推送中断补报**：连续拉取失败自动发出断联提醒并在恢复时补报，可选外部心跳 `MS_BARK_DEADMAN_URL`。
- **Podman Compose 无缝集成**：新增 `bark` 服务（`profiles: [bark]`，保持 `read_only: true`、`cap_drop: [ALL]` 与 `no-new-privileges:true` 安全加固），状态持久化于 `.podman/runtime/bark_state.json`，只需在服务器 `.env` 填入 3 行配置即可启用。
- **验收**：新增 [tests/test_bark.py](tests/test_bark.py) 7 项单元测试，全量回归 **`64 + 203 = 267 / 267 OK`**，零密钥泄露校验通过；已随 [Release `v1.2.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.2.0) 附上已签名 `MillenniumShield-podman.zip` 与 `MillenniumShield-linux.zip`。
- **特别致谢**：衷心感谢 [@KagetsuCey](https://github.com/KagetsuCey) 在 Web 平台架构、Podman 容器化部署方案及线上服务器托管运行上的大力支持与无私帮助！

---

## `[v1.1.1]` — 2026-12-27 · 第一期「风险驾驶舱」UI 升级、Podman 部署与小数张回测

> 本版本由 Gemini 规划审计 × 本地 Codex 协同实施，经隔离环境 **`260 / 260`** 全量回归与原 Ed25519 公钥（`bf3418e4...35001`）签名验签通过，保持零交易权限（`AUTO_TRADE=PROHIBITED`）与零新数据库迁移。

### 核心新增与升级
- **第一期「风险驾驶舱」界面升级（4 大模块）**：
  1. **总览 & 行情中心微观/宏观底牌条**：K 线图上方直观呈现永续基差（bps，`±12 bps` 预警高亮）、资金费率（bps/8H）、持仓量 OI、按周期精确折算的真实 24H 振幅（缺口自动降级 `—`）、24H 区间分位进度条（低位/中位/高位区间）与美债 10Y 收益率；
  2. **K 线图「盾预警线」叠加**：ECharts 主图自动叠加目标警戒线（金色虚线）与 24H 高/低参考虚线；
  3. **概率分析页升级**：同屏展示 `24H / 72H / 7D` 多期限横向进度条，新增可选「对照警戒价」支持**上下双边先触赛跑**堆叠占比条；
  4. **研究中心可视化**：网格回测结果优先展示「先高后低 vs 先低后高」双列对比卡片与 ECharts 双折线权益曲线图，评分/宏观/逆趋势任务以 KPI 卡片呈现，原始 JSON 收纳至二级折叠框。
- **Podman Compose 生产容器化**：新增 `compose.yaml`、`Containerfile`、`deploy/podman/`、Nginx Proxy Manager Stream TLS / `MS_CSRF_ORIGIN` 单一来源校验与 `static/forms.js` 表单提交前自动刷新 CSRF 令牌。
- **小数张网格回测与校时告警退役**：研究中心支持 `(0, 100000]` 最多 10 位小数张（如 `0.125` 张按 `0.0625` 模拟 50% 单次成交上限）；迁移 `0002_retire_host_clock_alerts` 收敛退役的宿主机校时告警。
- **验收**：新版平台与驾驶舱测试 **`57 / 57 OK`** + 旧版核心回归 **`203 / 203 OK`** = **`260 / 260 OK`**；已随 [Release `v1.1.1`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.1.1) 附上已签名 `MillenniumShield-podman.zip` 与 `MillenniumShield-linux.zip`。

---

## `[v1.1.0]` — 2026-12-25 · 本地 Web 指挥中心重构、Linux 单机部署包与门面升级

> 提交记录：`e55ab47`（`v1.1.0` 平台重构与 Release 附件发布）· `2644172`（GitHub 门面 v1.0→v1.1 对照、徽章与架构图升级）  
> 本版本在保持原版开发库（`p1-unified-integration`）零改动及安全门全锁定（`AUTO_TRADE=PROHIBITED`、仅公开只读行情、无交易私钥）前提下，完成平台级架构重构与可移植 Linux 交付包制作。

### 核心新增与重构
- **Web 指挥中心（8 大页面）**：基于 Django 5.2 + SQLite（本地）/ PostgreSQL（生产）构建总览仪表盘、行情中心、概率分析、风控中心、告警中心、研究中心、知识中心、系统管理 8 个页面（桌面与移动端适配，默认本机只读预览 `Start.cmd` → `http://127.0.0.1:8797/`）。
- **单机管理员安全加固**：管理入口 `Admin.cmd`（`http://127.0.0.1:8798/`）内置独立 `owner` 密码校验（≥12 位）、**TOTP 双重认证（`django-otp`）**与 8 个一次性恢复码，敏感操作二次验证；生产模式强制 `DEBUG=False`、HTTPS/HSTS/Strict Cookie 与 `MS_SECRET >= 50` 字符。
- **四个独立后台服务进程**：
  - `collector`：受限额（`12,500/24H`）公开 OKX 行情采集器，生产启动强校验 Linux 平台、NTP/chrony 时钟偏差（`<= 250ms`）与 Ed25519 发布签名；
  - `monitor`：状态转换告警与恢复监测；
  - `research`：BTC/ETH 四类离线研究任务（概率分析、滚动评分、网格路径模拟、宏观/逆趋势）；
  - `telegram`：只读私聊双向机器人（`/status` `/price` `/risk` `/prob` `/alert` `/report`），默认关闭（`MS_TELEGRAM_ENABLED=0`）。
- **分层历史数据迁移与可校验打包**：完整迁移 `1,059,797` 条历史 K 线与 `40,087` 条其他观测；`MillenniumShield-linux.zip`（`0.94 MB`）、`market-history.jsonl.gz`（`25.97 MB`）与 `SHA256SUMS.txt` 均通过 SHA-256 校验并随 [GitHub Release `v1.1.0`](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.1.0) 发布。
- **Linux 生产部署体系**：新增 `deploy/`（systemd 模板单元 `shield@.service`、Caddyfile、准备/切换/备份脚本与完整部署手册 `deploy/README.md`）。

### 验收、安全审计与实战记录
- **独立安全与体积审计**：逐文件扫描 181 个源码文件实现 **0 密钥泄露、0 下单接口**，自动排除 `.venv/`、`.cache/`、`data/*.sqlite*` 与 `dist/`。
- **全量离线回归实测**：新版平台测试 **`26/26 OK`**（含 10 卷知识中心 40+ 跨章链接校验）+ 旧版核心回归测试 **`203/203 OK`**（合计 **`229/229 OK`**，Django `check` 零告警）。
- **首个圣诞周期的真实市场教训（纳入 v1.2+ 研究待办）**：`2026-12-24 ~ 12-25` 期间在 `3.4%` 偏鹰 PCE 背景下，叠加圣诞欧美薄盘口与 `12-25 16:00 BJT` 约 `108 亿美元` 年度期权大交割拆对冲，盘面走出剧烈逆基本面轧空；后续版本计划将「月底/季末/年底大额期权交割前 48 小时 + 欧美假期薄盘口」纳入日历异常窗口预警。
- **上线前状态声明**：当前尚未连接 VPS；真实行情采集、Telegram 实发、离线 Ed25519 生产签名及连续 7 天生产运行验收保留至 VPS 上线阶段完成。

---

## `2026-12-24` · 10 卷可证伪研究知识库体系落成（`c37c917` → `3ff59c1`）

- **双翼架构重构（长期风险积累 × 瞬时极端释放）**：将知识库从 6 篇定性提纲全面升级为 **10 卷研究级体系**——新增贯穿全书的 **[00_经济与金融危机比较案例库](knowledge_base/00_经济与金融危机比较案例库.md)**（11 大宏观危机四维交叉解剖）与 **[07_金融市场极端事件与制度失效案例库](knowledge_base/07_金融市场极端事件与制度失效案例库.md)**（16 大极端事件，含 `1992 英镑 / 1997 泰铢 / 1998 香港 / 2015 瑞郎` 深度横向对照），并新增 **[08_国际汇率制度与货币保卫战专题](knowledge_base/08_国际汇率制度与货币保卫战专题.md)** 与 **[09_黑天鹅_流动性踩踏与市场微观结构专题](knowledge_base/09_黑天鹅_流动性踩踏与市场微观结构专题.md)**。
- **统一 10 段研究级规范与 7 项严谨勘误**：每章统一按「原始文献 → 数学模型 → 传导机制 → 历史案例 → 真实实证 → 反例 → 适用边界与证伪条件 → 跨学科关联 → 系统反向检验映射 → 可复现脚本」编写；逐项修正 TRPF 完整六项反作用因素（补齐第六项股份资本增长）、$R=x/(1-x)$ 明确为回本收益率而非破产概率、$P=CF/i$ 永续零增长前提、`2017–2026` 仅覆盖 2–3 个选举周期不可做统计推断、康波三大划界争议、`61,113` vs `61,531`/`61,321` 样本起止差异及第一章危机口径统一。
- **一键可复现统计脚本**：新增 [reproduce_kb_stats.py](knowledge_base/research_scripts/reproduce_kb_stats.py)（纯标准库、只读本地多年库），首次量化复现 7 年美国夏/冬令时 BJT 晚间 1 小时波动峰值迁移（`22:00` vs `23:00`）、极端基差后 24H 波动放大 `3.58×`、BTC 1H 超额峰度 `76.57`（`>=5σ` 实际发生 `252` 次，高于高斯预期约 `7,100` 倍）及 `corr(XAU, BTC) = 0.2305`。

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
