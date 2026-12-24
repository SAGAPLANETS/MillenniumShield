# Step 03 数据源验收矩阵与离线审查交接

范围：`STEP03_SOURCE_READINESS_OFFLINE_ONLY`。采集器基线 `1776906cb0e2aa226278690828667fd6966a7126`。仅重读 GitHub 源码和已归档证据，无新外部数据源 GET。本文不授予执行权限。贯穿全案：`STEP03_FULL_ACCEPTANCE=HOLD_REAL_SOURCE`、`STEP04=NOT_AUTHORIZED`、`PIT_VALID=0`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`。

## 验收矩阵

| 数据源／种类 | 已具备证据 | 仍不可宣称 |
|---|---|---|
| Treasury US2Y / US10Y | **真实来源单次验证通过**。一个 200，固定 2026 年 XML；复验 436 条，两种期限各 218。原 CI harness 用有序 LIMIT 造成误判，正式审计按两序列全表和原始 BLOB 判定 qualified source pass。 | 其他年份、持续可用、官方首次发布时间或 PIT；旧额度耗尽。 |
| BLS CPI 发布日历 | **真实来源单次验证通过**。一个 200，14 条排期。 | CPI 实际值 API、官方发布时间或 PIT；旧额度耗尽。 |
| Fed FOMC 会议日历 | **真实来源单次验证通过**。一个 200，16 条排期。 | 会议声明、实际利率、非例会覆盖或 PIT；旧额度耗尽。 |
| Cboe VIX 日终指数、EIA/FRED WTI 现货 | **仅离线通过**，分别为发布方 CDN、EIA 数据经 FRED 分发。 | 两个具体端点的响应、授权、日终可用窗口；`BLOCKED_REAL_SOURCE`。 |
| BLS NFP 日历、BEA PCE 日历 | **仅离线通过**，解析器有 HTML 夹具。 | 实际 HTML 布局和覆盖；`BLOCKED_REAL_SOURCE`。 |
| BLS CPI/NFP 月度数值、BEA PCE 指数经 FRED、Fed FOMC 声明 | **仅离线通过**，夹具覆盖 HTML/JSON/CSV 与对应排期。 | 实际响应、初值、修订历史或预期差；`BLOCKED_REAL_SOURCE`。 |
| DXY、QQQ、SOXX、黄金 | **来源／许可证／协议未就绪**。DXY 无已验机器可读来源；QQQ/SOXX 无已批准的市场成交价源；黄金历史取用与部署许可尚未对齐。 | 不用广义美元、ETF NAV、期货或 OTC 替代。 |
| Consensus / Surprise | **来源／协议未就绪**。没有获准且带发布前收据的共识源；现有公式的离线覆盖不等于可生产计算。 | 预期差需同口径、首发证据和历史误差 sigma。缺任何条件保持 UNAVAILABLE。 |
| 强平汇总、BTC/ETH ETF 净流入、稳定币 30 日供应量变化 | **类型、只读接口与离线解析已验；真实来源协议未就绪**。CoinGlass/Farside 等仅候选，稳定币还需确认链与桥接口径。 | 不发探测请求；不得以局部交易所或代理币种代称全市场。 |
| 扩展 OKX 历史 | **Step 02 维护离线通过／扩展额度未批准**。已有 Step 02 证据不是扩展端点、分页或 Step 03 宏观授权。 | 不进入本批；不回放旧额度。 |

归档核验：Treasury [Run 43738404480 / Artifact 14171530966](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43738404480/artifacts/14171530966)，ZIP SHA256 `dfb03b3b5832539365e7f6c284307d9a0a6b4bb41df6ae6f6aad4226ec0225dd`；两日历 [Run 43739103151 / Artifact 14171507112](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43739103151/artifacts/14171507112)，ZIP SHA256 `c3ec14410c809ffc18dc3ec8b7d9314b0d50ccbae36877171a050f869ce479a8`。重算两归档 ZIP 与三份原始响应哈希；原始响应和 SQLite BLOB 一致，重跑冻结解析器得到原条数，SQLite 完整性与外键检查正常，466 行官方首次发布时间均 NULL。15/15 日历证据文件哈希匹配。另见 [Issue #11 复审](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6898809655)。

## 端点审查与可单独批准的请求

全部 HTTPS 443。下面是按现有 target() 得出的明确范围，尚未执行。每行 **最多 1 GET，响应体 ≤2 MiB**，禁重试、跳转、凭据及备用域。可按行分批批复；若全部批准，**总上限 8 GET / 16 MiB 响应体**，不是 wire 上界。A 先取缺失的日历与确定的 FOMC 声明；B 取数值且先满足排期和入库前置；C 单独隔离日终风险。跨 FRED 月份或 Fed 声明日期变化不得自动换 URL；需新的固定范围。FRED 的 `cosd=2026-07-04` 与 2026 年 11 月运行时冻结实现一致。FOMC 的 2026-10-28 是归档会议日历相对当前快照的最近已到期日，固定路径只是实现候选；具体 HTTP 状态尚未知。

| 批次／源 | 确切候选 URL | 解析／单位与可用时间 | 风险、前置及失败口径 |
|---|---|---|---|
| A / NFP 日历 | `https://www.bls.gov/schedule/news_release/empsit.htm` | HTML 表：参考月、发布日期、美东发布时刻；排期无数值单位，首次发布时间 NULL。 | 栏位布局、跳转、封禁、错页；用透明 UA、遵从 BLS 条款；不把 CPI 日历的通过延伸到此页。 |
| A / PCE 日历 | `https://www.bea.gov/news/schedule/full` | HTML 的 Personal Income and Outlays 行；参考月、发布日期与美东时刻；独立接收时间。 | 标题变动、日期格式、跨年推断、缺时刻或不足排期；只在实际匹配到对应月时供后续回放。 |
| A / FOMC 实际 | `https://www.federalreserve.gov/newsevents/pressreleases/monetary20261028a.htm` | HTML 需匹配独立审定排期、日期、标题及利率区间；入库为联邦基金利率区间上限百分数。 | a 后缀、标题或区间措辞可能不匹配，禁试探其他尾缀。事件时间是排期下界，非首次发布时点；用已取得的 Fed 原始日历及其原收据绑定，不重抓。 |
| B / CPI 实际 | `https://api.bls.gov/publicAPI/v2/timeseries/data/CUSR0000SA0` | JSON，REQUEST_SUCCEEDED、精确 seriesID、M01–M12；季调 CPI-U 总指数，1982–84=100。 | 接口业务失败、修订、缺月；使用既有 CPI 日历收据。不能解读成 CPI 同比、环比或初值。 |
| B / NFP 实际 | `https://api.bls.gov/publicAPI/v2/timeseries/data/CES0000000001` | 同上；季调非农就业水平，千人，不是每月增量；事件时间用匹配排期。 | 必须先有 A 批合格 NFP 排期；整值入库兼容风险见下。无排期时不合成。 |
| B / PCE 实际 | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=PCEPI&cosd=2026-07-04` | CSV observation_date/PCEPI，季调链式价格指数 2017=100；BEA 原始系列、FRED 分发。 | 需要明确允许 FRED 分发端和存储/审计使用；先有 A 批 PCE 排期。缺列、点号缺失、无月份重叠、修订均不可冒充成功，非核心或同比指标。 |
| B / WTI 日值 | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=DCOILWTICO&cosd=2026-07-04` | CSV observation_date/DCOILWTICO；EIA Cushing 现货美元/桶，经 FRED 分发，不是期货。日标记以美东午夜储存。 | FRED 分发许可、假日缺值和修订；午夜不等于观测形成或发布时刻。只验原始与入库，任何同日日值特征准入另审。 |
| C / VIX 收盘 | `https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv` | CSV DATE/CLOSE；VIX 点数；美东午夜仅日期标签。 | 发布方文件可能带较长历史，超 2 MiB 则保留有限响应并停止；按发布方条款确认存储。盘中同日 CLOSE 不可当已形成日终特征；只做采集/解析/入库 smoke，收盘可用边界另审。 |

## 共用校验、离线发现与失败处置

- 冻结采集器校验原始 HTTP 状态、正文上限、HTTP Date 与收据时钟、源类型、格式及重复冲突；原始入库和派生事务分离，派生失败不会抹掉原始响应。默认 `Collector.once` 对若干失败可重试，**不能直接用于一次 GET 授权**；使用与日历验证相同原则的单次隔离 harness。无内容、HTML 错页、非 200、3xx、缺 HTTP Date、超限、解析失败、写入失败或来源受阻均按实际分层报告，不能成功兜底、访问代理或复跑。对于 HTTP 200 也要验证响应归属、实际入库数量与 raw BLOB 的哈希。
- 已复现独立的入库缺口：`macro.number("159000") → "1.59E+5"`、`macro.number("1000") → "1E+3"`，SQLite 数字输入校验拒绝这种格式；例如 `159001` 不触发。本轮只记录，不修改采集器。后续可先离线验证固定小数格式规范化（不改变单位与精度），并覆盖多个数值系列；若用冻结代码跑 smoke，允许按原样失败并保留正文，不将解析成功宣称入库成功。
- 数据形成、排期、采集端请求／接收、官方首次发布分别保留。HTTP Date 只用于粗校验源时钟，不能替代官方首次发布。按日源的午夜标签不能当作收盘；本轮不做日终边界修复。实时决策若允许沿用失联前值，应把来源 BLIND 状态一并传递；本轮不修改既有因果桥。实际值必须与先到的已审核排期匹配；归档装载保留原始接收时间，不把离线重放当作新发布。
- 此报告基于仓库已记录的提供方合同与此前审计授权；没有联网更新提供方网站条款。许可是否适用仍需在批准时由授权方确认。不能把公开可访问性当作自动采集权。

## 批准时需要锁定

1. 指定所选行、完整 URL（含参数）、依据／条款版本、用处、保存范围与私有工件保留期；对 FRED/Cboe 明确分发或留存许可。未选端点预算为零。
2. 指定获准独立执行端、UTC 有效起止、审批记录与部署责任方；独立审计分支、独立 SQLite、明确短超时（例如连接和读各 6 秒）、每行仅一次、总请求和正文预算；单次触发，仅首次运行尝试。不得以现有许可重跑 Treasury、BLS CPI 日历或 Fed FOMC 日历。
3. 冻结采集代码及哈希、记录解析器和语义验收条件；预先提供依赖的已审核日历收据键/原文 SHA 和时点。需要外部新增日历只走 A 批，不回退到未获准来源。
4. 每行产出请求/收据 UTC、HTTP 状态与 Date、原始响应字节和 SHA256、解析和入库分别计数、SQLite 完整性、退出码以及 CI Run/Job/Artifact。在 403、429、跳转、robots 或执行端限制时立刻停止这行，其他行仅在各自有独立批准时才可执行。

本轮测试：冻结 causal 7/7、remediation 11/11、macro 在 v4 的行为用例 9/9，加上归档复算，四组退出码均 0；原 v2→v3 精确版本迁移用例不在本轮 v4 行为集。此次仅新增文档和离线证据，不启用新 CI 或采集任务。旧审计、迁移、行情采集和 A6 不变。审计交接后停止；本报告未开放任何来源或 Step 04。
