# 🛡️ 千禧年之盾 · MillenniumShield `v1.4.0`

[![Release](https://img.shields.io/badge/version-v1.4.0-2ea44f?style=flat-square)](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest)
[![Tests](https://img.shields.io/badge/tests-297%2F297%20passing-brightgreen?style=flat-square)](#代码结构与验证)
[![Stack](https://img.shields.io/badge/Python%203.13%20%7C%20Django%205.2-3776ab?style=flat-square)](#架构总览)
[![History](https://img.shields.io/badge/history-1%2C059%2C797%20bars-6f42c1?style=flat-square)](#从旧版或独立数据包恢复)
[![Safety](https://img.shields.io/badge/AUTO__TRADE-PROHIBITED-d73a49?style=flat-square)](#安全与认识论边界)

> **快速直达**：[📦 下载已发布的签名部署包与校验文件](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest) · [📝 开发者日志（含作者的话）](CHANGELOG.md) · [📚 10 卷可证伪研究知识库](knowledge_base/README.md) · [🐳 Podman Compose 部署手册](deploy/podman/README.md) · [🐧 Linux 原生手册](deploy/README.md) · [🔄 v1.0 → v1.1 迁移说明](docs/migration.md)

个人行情观察、微观结构风险监测与离线量化研究平台。默认仅在本机只读浏览历史数据，所有页面显式标明数据来源；**仅使用公开行情，不配置账户交易密钥，永不自动下单**。风险模拟与历史概率仅作研究参考，不代表真实账户结果。

---

## 🌐 v1.4.0 · 盾牌综合研判与四语指挥中心

默认显示简体中文。在登录页或指挥中心顶部选择 **中文 / 繁體中文 / EN / 日本語**，浏览器会记住你的选择。研究结果、告警和管理日志按所选语言显示，原始记录保持不变。知识库目录支持四种语言，章节正文保留简体中文。

- **繁體中文** — 選擇 **繁體中文** 或開啟 `/?lang=zh-Hant`。行情、研判依據、圖表、研究結果和警示紀錄均以繁體中文顯示。知識庫章節保留簡體中文原文。
- **English** — Select **EN** or open `/?lang=en`. The dashboard, charts, research results, and alert history use English. Library chapters remain in Simplified Chinese.
- **日本語** — 画面上部の **日本語** を選ぶか、`/?lang=ja` を開いてください。チャート、分析結果、アラート履歴も日本語で表示されます。ライブラリの本文は簡体字中国語のままです。

### 盾牌综合研判

总览页的「市场状态」卡片汇总趋势、24 小时区间位置、市场情绪和风险。每次显示一个情景及 2–3 条依据。行情和日历沿用现有数据源，历史回放使用所选行情快照，宏观日历仍按当前时间计算。

- **高危防守**优先。遇到 R4、永续基差预警或未来 24 小时内的宏观事件即触发。超过 24 小时但不超过 72 小时的事件只提高风险标签。
- **偏多共振 / 偏空共振**要求趋势明确、位置已知，且价格没有进入同方向的极端区间，也没有检测到同方向拥挤。24 小时区间分位 ≤ 25% 为低位，≥ 75% 为高位。
- **信号冲突 · 观望优先**表示方向与位置或拥挤信号冲突，或方向明确但区间资料不足。资金费率 ≤ −0.2 bps 或基差 ≤ −10 bps 表示空头拥挤，资金费率 ≥ 1.5 bps 或基差 ≥ 12 bps 表示多头拥挤。费率和基差均缺失时，情绪显示「数据不足」。
- **震荡中性**表示趋势中性且未触发防守条件，可在网格沙盘中观察不同区间。

研判仅汇总规则命中情况。正式预测仍为「弃权」，自动交易始终为 `AUTO_TRADE=PROHIBITED`。

### 下载与校验

下方链接指向 GitHub 已发布的最新版本。使用本地 v1.4.0 时，请使用同一批次 `dist/` 下的部署包和校验文件。

按部署方式下载同一行的两个文件，在下载目录运行对应命令。部署请使用下表中的签名包。GitHub 自动生成的源码归档不含 `release.sig` 和 `release.pub`。

| 部署方式 | 签名部署包 | 校验文件 | Linux 校验命令 |
| --- | --- | --- | --- |
| [Podman Compose](deploy/podman/README.md) | [MillenniumShield-podman.zip](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/MillenniumShield-podman.zip) | [SHA256SUMS-podman.txt](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/SHA256SUMS-podman.txt) | `sha256sum -c SHA256SUMS-podman.txt` |
| [Linux 原生](deploy/README.md) | [MillenniumShield-linux.zip](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/MillenniumShield-linux.zip) | [SHA256SUMS.txt](https://github.com/SAGAPLANETS/MillenniumShield/releases/latest/download/SHA256SUMS.txt) | `sha256sum -c SHA256SUMS.txt` |

从 v1.3.0 升级到 v1.4.0无需新增数据库迁移。升级前备份数据库、配置和持久化目录。正在采集的实例请先按部署手册处理当前批次。Podman 用户保留 `.env` 和 `.podman/`，更新代码后运行 `python3 scripts/init_compose.py` 并按手册重建已启用的服务。沿用原 Ed25519 发布公钥，已有匹配的 `MS_RELEASE_PUBLIC` 无需更换。

---

## ✨ `v1.0.0 → v1.4.0` 升级一览

| 升级维度 | `v1.0.0`（2026-12-24） | `v1.4.0` |
| :--- | :--- | :--- |
| **交互界面** | 命令行快捷脚本（`run.py`） | **简中、繁中、英文、日文 Web 指挥中心**（盾牌综合研判、微观/宏观底牌条、K 线警戒线叠加、24H/72H/7D 多期限与双边先触赛跑、研究中心 ECharts 双路径权益曲线、小数张网格回测） |
| **安全认证** | 本地命令行无鉴权 | **独立 `owner` 密码（≥12位）+ TOTP 双重认证 + 8 个一次性恢复码** + 敏感操作二次校验 |
| **后台服务架构** | 单采集脚本 + 离线回放 | **5 个解耦守护进程**：`collector`（公开限额采集）/ `monitor`（告警状态机）/ `research`（任务队列）/ `telegram`（只读私聊机器人）/ **`bark`（15 秒 3 档急涨急跌云端警报）** |
| **移动端推送与交互** | 无内建机器人 | **双向私聊 Telegram 机器人 + 云端 3 档 Bark 急涨急跌/基差偏离/保命线推送**（均默认关闭，零凭据入库，服务器 7×24 运行不受本地休眠影响） |
| **数据分层与迁移** | 独立 SQLite 文件 | **分层存储**（本地 SQLite / 生产 PostgreSQL），完整迁移 **`1,059,797` 条历史 K 线 + `40,087` 条其他观测**，支持 SHA-256 校验独立恢复 |
| **部署交付能力** | 仅 Windows 本机运行 | **Podman Compose + Linux 双部署包**（`MillenniumShield-podman.zip` / `MillenniumShield-linux.zip` + Nginx Stream TLS/`MS_CSRF_ORIGIN` + Windows DPAPI Ed25519 签名） |
| **研究知识体系** | 6 篇定性提纲 | **10 卷可证伪研究知识库**（11 大宏观危机库 + 16 大极端事件与制度失效库 + 6 大基础支柱 + 汇率保卫战/黑天鹅专题 + 一键可复现脚本） |
| **自动化验证** | 27 项核心单测 | **`297 / 297` 全量回归通过**（平台与界面测试 94 项 + 旧版核心算法 203 项） |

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
| **总览仪表盘 / 行情中心** | 下拉切换品种，展开查看全部行情卡片。查看宏观日历、Bark 监控状态、K 线和成交量（北京时间） |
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
- **全量回归测试（297 项）**：`.\.venv\Scripts\python.exe scripts/regression.py`（新版平台与 Bark 守护 `94/94 OK` + 旧版核心 `203/203 OK`）。
- **重新构建发行包**：`.\.venv\Scripts\python.exe scripts/build_release.py`。

---

## 🔒 安全与认识论边界

- **安全门全锁定**：`AUTO_TRADE = PROHIBITED` · `FORMAL_TRADE_PERMISSION = DENY` · 零交易私钥 · 仅公开只读行情。
- **默认静默与零凭据入库**：`collector`、`telegram` 与 `bark` 均默认关闭，公开仓库与部署包不含任何个人令牌、Bark 设备地址或签名私钥。
- **版本演进记录**：完整迭代历史与作者手记请见 [CHANGELOG.md](CHANGELOG.md)。

---

## 🙏 致谢（Acknowledgements）

特别感谢 **KagetsuCey** 对本项目的倾力帮助——从 Web 平台重构、Podman 容器化部署方案搭建，到慷慨提供服务器资源与线上托管运行环境，让千禧年之盾真正从本机实验走向 7×24 稳定运行。非常感谢！
