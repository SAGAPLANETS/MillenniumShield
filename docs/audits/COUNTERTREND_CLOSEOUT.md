# 千禧年之盾｜逆趋势 V2 工程收尾和影子研究

## 裁决

CT-07、CT-08 和只读影子入口已实现并通过定向回归。原 V2 的 24H 结果及失败样本继续封存，沿用 `PREDICTIVE_EDGE_NOT_ESTABLISHED` 和 `REAL_FORECAST_NOT_AUTHORIZED`。本轮没有重跑大规模合成实验，没有新增或调节 M0–M3 特征、首段事件标签、0.5 预警阈值、折分或既有评分口径。补充的竞争风险终止口径独立标为 `FIRST_TERMINAL_CAUSE_CT07_V1`。

## CT-07｜竞争风险终止

竞争风险在首个终止原因时退出风险集。终止原因有原趋势恢复、大级别反转、已结束但未恢复原趋势。只有观察期结束时仍在进行、且尚无终止原因的事件才按右删失处理。同一根收盘同时确认恢复和普通结束时记为恢复。路径持续时间与竞争风险风险暴露分别保留，例如确认反转后价格路径仍可能延续。

| 原审计复现 | 持续时间 | 持续时间右删失 | 竞争风险结局 | 暴露至第几根 |
| --- | ---: | --- | --- | ---: |
| V2 原件 | 5 | 否 | UNRESOLVED | 25 |
| CT-07 | 5 | 否 | ENDED_WITHOUT_RESUMPTION | 5 |

加权 Aalen–Johansen 回归以三种终止各一和一条同点删失独立验证。该用例各时点风险集为 **4 → 2 → 1**，未恢复终止、恢复和反转的累计发生率依次为 **0.25、0.375、0.375**。原 V2 Vintage 仍可校验。现行评分器要求匹配的终止口径，旧记录用原归档评分器复现，不会被新口径静默重评。

[事件终止源码](<H:/MillenniumShield_Unified/p1-countertrend-research/development/forecast/countertrend_events.py>) · [竞争风险估计源码](<H:/MillenniumShield_Unified/p1-countertrend-research/development/forecast/countertrend.py>)

## CT-08｜发行时点和目标窗口

| 研究口径 | 窗口开始 | 可评分真值 | 当前用途 |
| --- | --- | --- | --- |
| ALIGNED_15M_V2 | 最近已收讫 15m 收盘后的下一边界 | 连续且及时收讫的 15m 闭合 K 线。单独验证空白期 | 继续使用 V2 首段事件定义，保留可比基准 |
| IMMEDIATE_EXACT | 当次实际决策的 UTC 时钟 | 发行与结束边界都与所用 K 线对齐，且完整覆盖整个窗口 | 研究 ±0.5% 价格边界是否触及，分开封存与评分 |

例如 23:00:05（北京时间）发行 1H 研究，15m 基准从 23:15:00 起算，空白 895 秒。即时口径始终从 23:00:05 起算，整分钟 1m 数据无法覆盖该精确切边，返回 `EXACT_WINDOW_REQUIRES_FINER_TIMESTAMPED_TRUTH`。预留带时间戳逐笔成交或有完整覆盖证明的亚分钟区间，当前未接入。整分钟发行可使用覆盖完整边界的 1m OHLCV。即时价格触及结果单独标记，继续用原 15m 标签定义评价逆趋势事件。

用真实逻辑逐期限验证闭合、间隔、实际收讫和自然到期。1H 的两种口径均已用协议夹具完成封存和到期评分，不需要 20D 记录。过早评级、异口径评分和事后补采均有拒绝机制。

## Step02 已有证据与需补齐项

只读检查两次现有实采，核对 **49 份原始响应**的字节数和 SHA256。K 线运行 `1f26e8401d9e42c3bdb898d0999a34b9` 有 37 份 1H、4H、1D 请求收据，覆盖 BTC 和 ETH。22:00 后的跨小时联动验证档案确认数据在 23:00 对应两条 1H 轨道实际闭合。快轨运行 `3926202d4a464d3ab9c6887aa34c9ebc` 有 Ticker、标记价和 OI 各四份原始响应。没有把这四份 OI 响应算作可用持续轨道。两个指定运行的收据均未覆盖本工单所需的前瞻 15m、1m、Funding 或 Step03 宏观/跨市场证据。检查范围为这两次指定的实采证据及其生产采集周期配置。

| 输入 | 当前缺口 |
| --- | --- |
| 真实 15m 闭合 K 线 | 缺 BTC、ETH 逐收盘直接收讫的连续轨道和独立封存。现有采集周期许可仍为 1H、4H、1D |
| 1m OHLCV 和更细数据 | 缺连续及时收讫的轨道。非分钟边界需精确时间戳和完整窗口覆盖 |
| OI 与 Funding | 有少量 OI 响应，缺通过时间资格且连续的 OI 轨道和 Funding 原始证据 |
| BTC/ETH 相对强弱 | 需两品种同一截止时刻、同一窗口的实际收讫 15m 轨道 |
| Step03 宏观与跨市场 | 缺报告时点可验证的发布与接收收据、数据版本和修订时间；当前只接受带时间与摘要的描述符，不进入冻结基准 |
| 自然到期模型证据 | 缺独立审核固定的决策、按期限训练样本和后续真值封存。各期限单独评分与晋级 |

[Step02 原始收据核对清单](<H:/MillenniumShield_Unified/MS_COUNTERTREND_CLOSEOUT_20261202/step02-inventory.json>)

## 只读影子研究入口

入口为 `development.assembly.countertrend_shadow`，含 `plan`、`qualify`、`issue`、`score`。只读取独立审核固定的本地材料。写出仅限指定的新研究收据文件，整份收据落盘后一次发布，现有文件不覆盖。CLI 发行和评分用当次实际 UTC 时钟，`--issued-at` 仅用于规划比较。影子结果不进入真实 RUN、路由或交易权限。

### 输入合同

- 所有外层资料采用 `COUNTERTREND_SHADOW_EVIDENCE_V1`，注明品种、用途和资料角色。真实前瞻资料为 `REAL_PROSPECTIVE_SHADOW`，历史研究为 `HISTORICAL_RESEARCH_ONLY`。预期 SHA256 从独立审核渠道取得。历史材料只供查看，不能用来签发前瞻预测。
- `DECISION` 含 `as_of` 和 `captures`，可选 `one_minute_captures`、`peer_15m_captures`、`auxiliary`。K 线可直接引用 Step02 原生文件，描述符是 `{"step02_receipt":"绝对路径/receipt.json","receipt_sha256":"独立摘要"}`。会读取同目录 `response.bin` 并核实际长度、原始字节、品种、周期和收讫时间。确认采用 `DIRECT` 与接收时间，不依赖接口名称判断是否为补采。
- `TRAINING` 含 `horizon`、`profile`、`truth_bar` 和 `examples`。每项为原始 `decision` 和 `truth` 对。按已收讫的到期真值、同品种、同方向、同口径、24 小时禁区、互不重叠窗口筛选，最低四项有效支持。只运行冻结的 V2 基础率公式，保留单类事实和实际支持。没有引入正式模型权重或重训。
- `TRUTH` 含对应影子 `vintage_sha256`、`as_of` 和 `captures`。只为该 Vintage 的期限结算。K 线真值需闭合且收讫符合时间资格。补采不能充当前瞻真值。发行和评分收据分别封存。

### 可直接运行的只读预检

```powershell
Set-Location 'H:\MillenniumShield_Unified\p1-countertrend-research'
python -B -X utf8 -m development.assembly.countertrend_shadow qualify
python -B -X utf8 -m development.assembly.countertrend_shadow plan --horizon 1H --profile IMMEDIATE_EXACT --truth-bar 1m --issued-at '2026-12-01T15:00:05Z'
python -B -X utf8 -m development.assembly.countertrend_shadow plan --horizon 1H --profile ALIGNED_15M_V2 --truth-bar 15m --issued-at '2026-12-01T15:00:05Z'
```

首两条在现有条件下返回 `BLOCKED` 和退出码 2。具备独立封存材料后，`issue` 接受 `--decision`、`--decision-pin`、`--training`、`--training-pin`、`--horizon`、`--profile`、`--truth-bar` 和 `--output`。`score` 接受原决策及其摘要，加 `--vintage`、`--vintage-pin`、`--truth`、`--truth-pin` 和 `--output`。完整参数可用 `-h` 查看。

本轮实际影子资格为 `INDEPENDENT_PROVENANCE_PIN_REQUIRED`。仍无真实影子预测签发，正式 `PIT_VALID=0`、`ABSTAIN`、`WAIT`、`DENY` 和 `PROHIBITED`，公网 GET 为 0。

## 工程与验证

固定 Git HEAD 保持 `4a2d7ff2421cd62e89418a2922b02be86092cb5f`。V2 七份源码按原 SHA256 留档，原研究 JSON 和 SQLite 的 SHA256 保持一致。只改该候选工作树，保留 79 项冻结文件和生产 RUN。28 项定向用例全通过，含 7 项新回归。未提交、推送或合并。

[完整 V2→收尾补丁](<H:/MillenniumShield_Unified/MS_COUNTERTREND_CLOSEOUT_20261202/countertrend-closeout.patch>) · [验证日志](<H:/MillenniumShield_Unified/MS_COUNTERTREND_CLOSEOUT_20261202/validation.log>) · [SHA256 清单](<H:/MillenniumShield_Unified/MS_COUNTERTREND_CLOSEOUT_20261202/SHA256SUMS.txt>)
