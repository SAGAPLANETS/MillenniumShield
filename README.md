# 🛡️ 千禧年之盾 · MillenniumShield `v1.6.1`

[![Release](https://img.shields.io/badge/version-v1.6.1-2ea44f?style=flat-square)](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest)
[![Tests](https://img.shields.io/badge/tests-324%2F324%20passing-brightgreen?style=flat-square)](#代码结构与验证)
[![Stack](https://img.shields.io/badge/Python%203.13%20%7C%20Django%205.2-3776ab?style=flat-square)](#架构总览)
[![History](https://img.shields.io/badge/history-1%2C059%2C797%20bars-6f42c1?style=flat-square)](#从旧版或独立数据包恢复)
[![Safety](https://img.shields.io/badge/AUTO__TRADE-PROHIBITED-d73a49?style=flat-square)](#安全与认识论边界)

> **快速直达**：[📦 下载已发布的签名部署包与校验文件](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest) · [📝 开发者日志（含作者的话）](CHANGELOG.md) · [📚 10 卷可证伪研究知识库](knowledge_base/README.md) · [🐳 Podman Compose 部署手册](deploy/podman/README.md) · [🐧 Linux 原生手册](deploy/README.md) · [🔄 v1.0 → v1.1 迁移说明](docs/migration.md)

个人行情观察、微观结构风险监测与离线量化研究平台。默认仅在本机只读浏览历史数据，所有页面显式标明数据来源；**仅使用公开行情，不配置账户交易密钥，永不自动下单**。风险模拟与历史概率仅作研究参考，不代表真实账户结果。

---

## 📜 版本演进总览（`v1.0.0` → `v1.6.0`）

| 版本 | 核心改进 | 回归测试 |
| :--- | :--- | :---: |
| **`v1.0.0`** | 7×24 实采闭环收官、Bus V5 因果时间表、12 步纸面研究流水线、Ed25519 发布签名锚点与 10 卷可证伪金融研究知识库 | `203` |
| **`v1.1.0`** | 重构为 Django 5.2 八页面 Web 指挥中心 + 独立 4 后台进程（采集/监测/研究/Telegram）、TOTP 双因素管理员认证、分层数据恢复包与 Linux 原生部署体系 | `229` |
| **`v1.1.1`** | 第一期「风险驾驶舱」UI（基差/费率/OI/24H 分位/美债 10Y 底牌条、K 线预警线、双边先触赛跑、回测双曲线图）、Podman Compose 容器化与小数张网格回测 | `260` |
| **`v1.2.0`** | 新增第 5 个后台进程 `workers/bark.py` 与 Podman `bark` Profile：云端 7×24 三档急涨急跌警报、纯基差偏离归因、三轨毛刺过滤与保命价格预警线 | `267` |
| **`v1.3.0`** | 暗黑量化终端与浅色主题切换、简中/英语/日语三语指挥中心、折叠品种栏、72H 宏观日历横幅、Bark 状态卡片与风控中心交互式网格生存沙盘 | `285` |
| **`v1.4.0`** | 总览页新增只读「盾牌综合研判」（趋势/24H 位置/情绪/风险五态研判）与完整繁體中文（`zh-Hant`）四语界面 | `297` |
| **`v1.5.0`** | 双尺度「市场天气预报」（24H–72H 短时天气 vs 7D–30D 中长展望共振/背离对照）与风控中心短时/长周期网格参考草稿（一键填入沙盘与压力测算） | `307` |
| **`v1.5.1`** | 浏览器端零刷新全球六大金融时区切换（北京/东京/纽约/洛杉矶/伦敦/UTC），默认跟随语言并自动适配夏令时与冬令时 | `314` |
| **`v1.5.2`** | 新增三道实战风控哨兵（期权到期/欧美假期薄盘/季末收盘非数据异常窗口、现货托底防逼空 `spot_squeeze`、事件落地反抽预警 `post_event_rebound`）与 Podman 安全原地升级脚本 `scripts/upgrade_podman.py` | `321` |
| **`v1.6.0`** | 总览页 K 线正上方与风控草稿区置顶「大白话结论卡 + 网格生存红线」（直出 `MA7/MA25` 数值方向、30 天箱体极值与逼空/薄盘原因），并修正 CPI/PCE 半点事件闭合柱边界 | `322` |
| **`v1.6.1`** | 零新增外部数据源补齐总览实战盘口脉搏：严格五门倾向研判与可证伪失效线、1H 放量异动倍数、24H 双点分位条（灰点 4H 前 vs 红点当前）、自动三道观察线与情景分支及 1–4H / 24H / 7–30D 节奏条 | **`324`** |

---

## 📊 v1.6.1 · 严格五门倾向研判、1H 放量异动与三道观察线

- **严格五门倾向研判 + 可证伪失效线**：总览顶部大白话卡新增高对比倾向卡，所有「顺势关注 / 忌低位追空小心急弹 / 忌高位追多小心回踩 / 观望禁区」必须同时通过中期均线、短时结构、24H 分位、费率情绪、日历与量能冲击五道硬门（任意危险条件一票否决），并强制绑定明确的箱体失效线。

- **1H 放量异动检测**：自动计算最新闭合 1H 成交量相对前一小时与近 24H 均值的倍数及小时振幅（`≥ 3×` 自动写入顶部大白话结论卡，且在缺同步 OI/主动盘数据时严谨标注不单独归因清算）。
- **24H 双点分位条**：在 24H 区间分位条上同时标出 **4 小时前位置（灰点）** 与 **当前位置（红点）** 及 4H 涨跌幅，一眼看穿价格是从箱体中位砸入低位还是冲入高位。
- **自动三道观察线与三行情景分支**：按最近 20H 原震荡箱体与最新 4H 破位状态，自动输出关键观察线（低点/高点观察线、原箱体下沿与上沿）及「延续 / 弱势整理 / 收复重估」三行大白话分支。
- **1–4H / 24H / 7–30D 三档节奏速览**：总览结论卡内置三列节奏条，把短线破位、24H 市场状态与中长展望同屏对齐。

---

## 🚨 v1.6.0 · 总览置顶大白话结论卡与网格生存红线

- **总览正上方直给大白话结论卡**：不再把 `MA7 / MA25` 均线方向、近 30 天箱体高低点、逼空/反抽和异常日历风险藏在右侧窄栏和折叠框里，打开总览页第一眼直接亮出红/琥珀/绿高对比结论、带真实数字的大白话依据与「网格生存红线」（同步显示在风控中心网格草稿顶部）。
- **半点事件边界修正**：`post_event_rebound` 按 1H 闭合时间（`b.ts + 1H <= ev_ms`）严格划分事件前后 K 线，避免 CPI/PCE 半点发布时把事件后波动混入事件前基准，并将事件前最小样本收紧至至少 6 根闭合小时线。

---

## 🛡️ v1.5.2 · 实战风控三道哨兵与安全原地升级

- **非数据异常日历窗口**：无需手动配置 `calendar.json`，自动按 UTC 规则识别月度/季度/年度期权到期（每月最后周五 `08:00 UTC`）、欧美假期薄盘（圣诞、元旦、感恩节、独立日）及季末/年末收盘窗口。总览日历横幅区分「宏观数据」与「结构性窗口」标签；命中时风控中心短时网格草稿自动放宽区间 `1.25×` 并下调杠杆 1 档。
- **现货托底 / 防逼空哨兵（`spot_squeeze`）**：复用现有只读行情与基差/费率，在价格走强且永续持续贴水（`≤ -3.5 bps`）、资金费率偏低（`≤ 0.5 bps/8H`）时，在盾牌研判标注「现货托底 / 防逼空」，并在短时网格草稿中规避窄顶做空、放宽上沿。
- **事件落地反抽预警（`post_event_rebound`）**：当 `FOMC / CPI / PCE` 事件落地后 1–4 小时内未跌破事件前 12H 低点且收回中位时，在短时天气卡片中提示警惕利空出尽反抽。
- **Podman 安全原地升级工具**：内置 `scripts/upgrade_podman.py` 与升级文档，在临时目录校验解压并自动跳过 `.env`、`.podman/` 及定制 `compose.yaml`，避免覆盖生产网络与 Dockge 标签。

---

## 🌐 v1.5.1 · 金融时区切换

默认显示简体中文。在登录页或指挥中心顶部选择 **中文 / 繁體中文 / EN / 日本語**，浏览器会记住你的选择。研究结果、告警和管理日志按所选语言显示，原始记录保持不变。知识库目录支持四种语言，章节正文保留简体中文。

- **繁體中文** — 選擇 **繁體中文** 或開啟 `/?lang=zh-Hant`。行情、研判依據、圖表、研究結果和警示紀錄均以繁體中文顯示。知識庫章節保留簡體中文原文。
- **English** — Select **EN** or open `/?lang=en`. The dashboard, charts, research results, and alert history use English. Library chapters remain in Simplified Chinese.
- **日本語** — 画面上部の **日本語** を選ぶか、`/?lang=ja` を開いてください。チャート、分析結果、アラート履歴も日本語で表示されます。ライブラリの本文は簡体字中国語のままです。

### 选择显示时区

在登录页或顶部语言按钮旁选择时区。默认选择「跟随语言」。简体中文和繁體中文使用上海时间，日语使用东京时间，英语使用纽约时间。也可以手动选择下表任一时区。

| 显示时区 | IANA 标识 | UTC 偏移（标准时间 / 夏令时间） |
| --- | --- | --- |
| 北京 | `Asia/Shanghai` | +08:00 |
| 东京 | `Asia/Tokyo` | +09:00 |
| 纽约 | `America/New_York` | −05:00 / −04:00 |
| 洛杉矶 | `America/Los_Angeles` | −08:00 / −07:00 |
| 伦敦 | `Europe/London` | +00:00 / +01:00 |
| 协调世界时 | `UTC` | +00:00 |

切换后页面会立即更新时钟、行情截止时间、宏观日历、告警、Bark 轮询记录、研究任务和图表，保留当前缩放和表单输入。K 线提示框显示该时刻的 UTC 偏移，方便区分夏令时结束时的重复小时。浏览器通过原生 `Intl.DateTimeFormat` 换算时间，用 `localStorage` 的 `ms_tz` 保存手动选择。恢复「跟随语言」会清除手动设置。

显示时区仅影响浏览器。接口时间与采集批次封存日仍使用 UTC，Telegram 日报固定按 UTC+8 发送。更改显示时区不会修改历史数据或原始投递记录。

### 市场天气预报

总览页并列展示两个周期的规则判断。它们描述已闭合行情，不给出未来涨跌概率。只使用当前标的和所选数据源，不跨缺口拼接 K 线。

| 时间尺度 | 计算依据 | 数据不足时 |
| --- | --- | --- |
| 24H–72H 短时天气 | 沿用盾牌综合研判。用最近 48–72 个小时对数收益率的样本标准差乘以 √48，得到 48H 波动率。 | 少于 49 根连续闭合小时线时，保留已有状态和风险提示，暂停短时天气和草稿。 |
| 7D–30D 中长展望 | 独立使用日线或 4H 线。对照 7、14 和 30 日高低点，比较 7 日与 25 日均价。数据不足 25 日时改用 14 日均价。 | 少于 15 根连续日线且少于 85 根连续 4H 线时，暂停中长展望和周期比较。只展示已覆盖的区间。 |

中长周期均线差的绝对值须达到 0.5% 和 14 日样本折算日波动率一半中的较大值，且 14 日区间位置在均线方向对应的半区。其余情况显示箱体震荡。7 日或 14 日样本折算日波动率达到 6% 时，优先显示高波动雷雨。点击均线一行可核对实际取样周期、均线差、价格区间和波动率。

### 网格周期参考草稿

风控中心的两个标签分别提供常规和防守草稿。短时以 48H 波动率的 1.1 倍和 1.8 倍作为半宽，格数限制为 10–40。长周期以 14D 波动率的 1.3 倍和 2 倍作为半宽，格数限制为 12–50。长周期波动尺度下限为 14 日相对振幅的 35%，上限为 30 日相对振幅，缺少 30 日数据时改用 14 日。相对振幅以小时收盘价为分母。半宽上限为 85%，方向偏移为半宽的 10%。页面显示按实际格数折算的间距。

选择「一键填入沙盘」会清空手动强平价，更新方向、区间、杠杆、格数和缓冲条，并向本站提交只读的压力测算请求。风控压力模型按整数张测算，研究中心仍支持小数张。草稿只供离线模拟，不构成投资建议，不连接交易账户或自动下单。

### 盾牌综合研判

总览页的「市场状态」卡片汇总趋势、24 小时区间位置、市场情绪和风险。每次显示一个情景及 2–3 条依据。行情和日历沿用现有数据源，历史回放使用所选行情快照，宏观日历仍按当前时间计算。

- **高危防守**优先。遇到 R4、永续基差预警或未来 24 小时内的宏观事件即触发。超过 24 小时但不超过 72 小时的事件只提高风险标签。
- **偏多共振 / 偏空共振**要求趋势明确、位置已知，且价格没有进入同方向的极端区间，也没有检测到同方向拥挤。24 小时区间分位 ≤ 25% 为低位，≥ 75% 为高位。
- **信号冲突 · 观望优先**表示方向与位置或拥挤信号冲突，或方向明确但区间资料不足。资金费率 ≤ −0.2 bps 或基差 ≤ −10 bps 表示空头拥挤，资金费率 ≥ 1.5 bps 或基差 ≥ 12 bps 表示多头拥挤。费率和基差均缺失时，情绪显示「数据不足」。
- **震荡中性**表示趋势中性且未触发防守条件，可在网格沙盘中观察不同区间。

研判仅汇总规则命中情况。正式预测仍为「弃权」，自动交易始终为 `AUTO_TRADE=PROHIBITED`。

### 下载与校验

下方链接指向 GitHub 已发布的最新版本。使用本地 v1.5.1 时，请使用同一批次 `dist/` 下的部署包和校验文件。

按部署方式下载同一行的两个文件，在下载目录运行对应命令。部署请使用下表中的签名包。GitHub 自动生成的源码归档不含 `release.sig` 和 `release.pub`。

| 部署方式 | 签名部署包 | 校验文件 | Linux 校验命令 |
| --- | --- | --- | --- |
| [Podman Compose](deploy/podman/README.md) | [MillenniumShield-podman.zip](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/MillenniumShield-podman.zip) | [SHA256SUMS-podman.txt](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/SHA256SUMS-podman.txt) | `sha256sum -c SHA256SUMS-podman.txt` |
| [Linux 原生](deploy/README.md) | [MillenniumShield-linux.zip](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/MillenniumShield-linux.zip) | [SHA256SUMS.txt](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/SHA256SUMS.txt) | `sha256sum -c SHA256SUMS.txt` |

从 v1.5.x / v1.6.0 升级到 v1.6.1 无需新增环境变量或数据库迁移。升级前备份数据库、配置和持久化目录。正在采集的实例请先按部署手册处理当前批次。Podman 升级必须保留原 `.env`、`.podman/` 和定制 `compose.yaml`。按[升级流程](deploy/podman/README.md#podman-upgrade)使用 `scripts/upgrade_podman.py` 在临时目录解压并剔除通用配置，再覆盖源码和重建已启用的服务。沿用原 Ed25519 发布公钥。

---

## ✨ `v1.0.0 → v1.5.1` 升级一览

| 升级维度 | `v1.0.0`（2026-12-24） | `v1.5.1` |
| :--- | :--- | :--- |
| **交互界面** | 命令行快捷脚本（`run.py`） | **简中、繁中、英文、日文 Web 指挥中心**（双尺度天气、网格周期草稿、盾牌综合研判、微观/宏观底牌条、K 线警戒线叠加、24H/72H/7D 多期限与双边先触赛跑、研究中心 ECharts 双路径权益曲线、小数张网格回测） |
| **安全认证** | 本地命令行无鉴权 | **独立 `owner` 密码（≥12位）+ TOTP 双重认证 + 8 个一次性恢复码** + 敏感操作二次校验 |
| **后台服务架构** | 单采集脚本 + 离线回放 | **5 个解耦守护进程**：`collector`（公开限额采集）/ `monitor`（告警状态机）/ `research`（任务队列）/ `telegram`（只读私聊机器人）/ **`bark`（15 秒 3 档急涨急跌云端警报）** |
| **移动端推送与交互** | 无内建机器人 | **双向私聊 Telegram 机器人 + 云端 3 档 Bark 急涨急跌/基差偏离/保命线推送**（均默认关闭，零凭据入库，服务器 7×24 运行不受本地休眠影响） |
| **数据分层与迁移** | 独立 SQLite 文件 | **分层存储**（本地 SQLite / 生产 PostgreSQL），完整迁移 **`1,059,797` 条历史 K 线 + `40,087` 条其他观测**，支持 SHA-256 校验独立恢复 |
| **部署交付能力** | 仅 Windows 本机运行 | **Podman Compose + Linux 双部署包**（`MillenniumShield-podman.zip` / `MillenniumShield-linux.zip` + Nginx Stream TLS/`MS_CSRF_ORIGIN` + Windows DPAPI Ed25519 签名） |
| **研究知识体系** | 6 篇定性提纲 | **10 卷可证伪研究知识库**（11 大宏观危机库 + 16 大极端事件与制度失效库 + 6 大基础支柱 + 汇率保卫战/黑天鹅专题 + 一键可复现脚本） |
| **自动化验证** | 27 项核心单测 | **`314 / 314` 全量回归通过**（平台与界面测试 111 项 + 旧版核心算法 203 项） |

---

## 🧭 架构总览

```mermaid
flowchart LR
    U["本机浏览器 / 移动端<br/>只读 :8797 | 管理 :8798 (TOTP)"] --> W["Django 5.2 Web 指挥中心<br/>(8 大页面 + 知识中心)"]
    TG["Telegram 私人会话<br/>(/status /price /risk /prob /alert /report)"] <--> WT["workers/telegram.py<br/>(默认关闭 · 仅私聊只读)"]
    OKX["OKX 公开只读 REST<br/>(硬上限 12,500/24H · 零私钥)"] --> WC["workers/collector.py<br/>(Linux + 磁盘空间检查 + Ed25519 验签)"]
    W & WT & WC & WM["workers/monitor.py<br/>(状态转换告警/恢复)"] & WR["workers/research.py<br/>(BTC/ETH 4类离线研究)"] <--> DB[("分层存储<br/>本地 SQLite / 生产 PostgreSQL<br/>1,059,797 K线 + 40,087 观测")]
    KB["10 卷可证伪研究知识库<br/>(00-09 + 可复现统计脚本)"] --> W
    CORE["src/development<br/>(203 项回归验证的旧版核心模型)"] --> W & WR
```

---

## 🖥️ Windows 本机快速启动

在工程根目录双击 **`Start.cmd`**，浏览器打开 **[只读指挥中心](http://127.0.0.1:8797/)**。  
全新副本需本机安装 Python 3.13 与 `pip`，首次启动会自动创建 `.venv` 并按 `requirements.lock` 安装依赖；按 `Ctrl+C` 停止。

需要提交研究任务或修改通知设置时，运行 **`Admin.cmd`**，再打开 **[管理员入口](http://127.0.0.1:8798/)**：
- 初次运行请在私人终端设置至少 12 位的独立密码，用验证器扫描终端二维码输入 6 位动态码，并将 8 个一次性恢复码离线保存；
- 系统仅有 `owner`，登录无需用户名，重要设置需二次验证密码与新动态码；
- 两个本机入口默认均禁用外部实时采集与 Telegram 外发，**请勿将本机开发服务器直接暴露到公网**。

### 八大页面速览

| 页面 | 功能说明 |
| :--- | :--- |
| **总览仪表盘 / 行情中心** | 下拉切换品种，展开查看全部行情卡片。查看宏观日历、Bark 监控状态、K 线和成交量（按所选时区显示） |
| **概率分析** | 设置目标价与期限，对比历史样本频率与解析模型估计，显式标注有效独立样本与拒答原因 |
| **风控中心** | 通过网格沙盘查看清算缓冲与区间边界，调整假设参数进行压力测试（不读取真实持仓，无下单接口） |
| **告警中心** | 核对事件触发、恢复及通知投递记录（历史回放绝不触发实时推送） |
| **研究中心** | 管理员可提交/取消 BTC、ETH 四类离线回放任务，追踪参数、样本截止时间与结果 |
| **知识中心** | 站内阅读 [10 卷可证伪研究知识库](knowledge_base/README.md)（含 40+ 跨章案例锚点跳转） |
| **系统管理** | 核对数据集、服务心跳、请求预算、批次与审计记录，配置分级推送、日报与价格目标 |

---

## 📦 从旧版或独立数据包恢复

全新空库支持两种恢复方式（均在项目根目录运行）：

1. **从本机旧目录迁移**：在 PowerShell 7 运行 `./scripts/stage-v1.ps1 -Source 'H:\MillenniumShield_Unified'`，再执行 `.\Start.cmd`（自动核对文件摘要并跳过活跃 WAL，已导入数据集自动去重）。
2. **从独立数据包恢复**。从 [v1.1.0 历史数据发布页](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.1.0) 下载 `market-history.jsonl.gz` 和该版本的 `SHA256SUMS.txt`，一并放入 `dist/`。请与当前版本的程序校验文件分目录保存。已有数据的实例无需重新导入。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.lock
& $py manage.py migrate --noinput
$sum = ((Get-Content dist/SHA256SUMS.txt | Where-Object { $_.EndsWith('  market-history.jsonl.gz') }) -split ' ')[0]
& $py manage.py history_pack restore dist/market-history.jsonl.gz --sha256 $sum
.\Start.cmd
```

数据包包含 **8 个公开研究数据集、`1,059,797` 根 K 线与 `40,087` 条其他观测**；整包恢复若遇摘要、行数或数据源冲突会自动回滚。

---

## 🔬 代码结构与验证

- `src/millenniumshield/`：Django Web 8 页面、导入/封存适配器、行情与事件服务及 5 个独立后台进程（`collector` / `monitor` / `research` / `telegram` / `bark`，本地 SQLite，生产 PostgreSQL）。
- `src/development/`：完整保留并迁移的旧版核心量化模型、微观告警与审计算法（迁移边界见 [docs/migration.md](docs/migration.md)，旧版审计归档见 [docs/audits/](docs/audits/)）。
- `knowledge_base/`：[10 卷研究级可证伪知识库](knowledge_base/README.md) 与一键复现统计脚本 [reproduce_kb_stats.py](knowledge_base/research_scripts/reproduce_kb_stats.py)。
- `deploy/`：完整 Podman Compose 容器部署与 Linux 原生部署方案（[Podman 手册](deploy/podman/README.md) / [Linux 原生手册](deploy/README.md)）。
- **全量回归测试（324 项）**：`.\.venv\Scripts\python.exe scripts/regression.py`（新版平台与四语界面/风控哨兵 `121/121 OK` + 旧版核心 `203/203 OK`）。完整运行时区与夏令时测试需要本机可用的 Node.js，无需安装 npm 包。部署服务不依赖 Node.js。
- **重新构建发行包**：`.\.venv\Scripts\python.exe scripts/build_release.py`。

---

## 🔒 安全与认识论边界

- **安全门全锁定**：`AUTO_TRADE = PROHIBITED` · `FORMAL_TRADE_PERMISSION = DENY` · 零交易私钥 · 仅公开只读行情。
- **默认静默与零凭据入库**：`collector`、`telegram` 与 `bark` 均默认关闭，公开仓库与部署包不含任何个人令牌、Bark 设备地址或签名私钥。
- **版本演进记录**：完整迭代历史与作者手记请见 [CHANGELOG.md](CHANGELOG.md)。

---

## 🙏 致谢（Acknowledgements）

特别感谢 [@KagetsuCey](https://github.com/KagetsuCey) 对本项目的倾力帮助——从 Web 平台重构、Podman 容器化部署方案搭建，到慷慨提供服务器资源与线上托管运行环境，让千禧年之盾真正从本机实验走向 7×24 稳定运行。非常感谢！
