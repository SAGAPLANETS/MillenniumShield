# Step05 第四阶段：存量映射、待批补采、前瞻证据起点

固定基线 `a9f4b67b901f5b8bfce4ad574206ffc519e31f72`；[独立审计](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/13#issuecomment-6965455286)。本工件不授予采集、交易或后续阶段权限。

| 分项 | 当前裁决 |
| --- | --- |
| 批准档案的字节校验、六轨只读解码及库内映射 | VERIFIED（仅档案内可重复验证的证据） |
| 额外历史页、有效 P1 grant、前瞻独立批准及时间见证 | BLOCKED / MISSING |
| 同一决策时点六轨合格输入、真实发行与训练/校准/未来评分 | BLOCKED；真实研究继续 ABSTAIN |
| Step03 宏观来源全量、实际采集身份和历史可见性 | HOLD_REAL_SOURCE / UNVERIFIED |

## 已完成：复现固定档案

使用 [Step02 Run 43661835045 / Artifact 14140611257](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43661835045/artifacts/14140611257)。`verify_archive.py` 是标准库、无网络的证据脚本；只读校验 ZIP SHA、CRC、库 SHA 和空 WAL；在临时副本以 `mode=ro&immutable=1` 读取，退出前重算数据库字节 SHA。固定库 v2，完整性 OK，外键检查空。逐一重算 20 条 raw body SHA；六份 HTTP 200 原始页各 100 条（99 闭合、1 未闭合）。共 600 条映射，包括 594 条可供回溯研究的闭合原始记录；18 条逐字段匹配库内已存的归一化记录，余下 576 条只有原页、未写库。6 条未闭合排除。每条可由 raw ID、receipt key、原页索引、原始 OHLCV、开闭时钟以及已有 record key/revision 重放定位。原始等级保留 `REAL_OBSERVED_UNVERIFIED`，衍生回放用途为 `UNVERIFIED_RESEARCH_REPLAY_ONLY`；没有事前可见性声明。

```bash
python development/forecast/evidence/step05_phase4/verify_archive.py /path/to/step02.zip
python development/forecast/evidence/step05_phase4/verify_archive.py /path/to/step02.zip --mapping
```

第一条输出与 `receipt_mapping_summary.json` 一致；第二条另输出 600 条映射；规范化映射序列的 SHA256 为 `42565a9723c75430ad1dab2f731415d41ce5b431f200d70142994bb019891b0f`。Work 用 Python 3.12.14 独立复算，核对两个输出的公共字段相同，映射 600 条、18 条已有记录；向临时 ZIP 追加一个字节的负例得到 `ARCHIVE_SHA_MISMATCH`（未改原件）。JSON summary 包含每页 hash、日期、请求、游标和映射摘要。

## 待批：只补固定历史缺口

P1 核对：档案里的 `USER_PUBLIC_READONLY_ACCEPTANCE_20261115` 对应[已执行的单次 smoke](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/41bbeca40d33a9faa2b0a8aa35d9a37d7b1eddc9/.github/workflows/step02-live-public-get.yml)，[Step03 收口](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/a9f4b67b901f5b8bfce4ad574206ffc519e31f72/development/collectors/STEP03_RESTRICTED_ENGINEERING_CLOSEOUT.md)也明确该范围不覆盖更广历史或持续访问。既有阶段 R 记录是待批，未取得可验证的增量 grant、有效期、独立执行身份和可信预算；其 `32 GET/4 MiB` 草案及旧 P1 试采额度均不可继承。本轮 `NEW_MARKET_GET=0`，没有请求任何下方 URL。

**最小候选（待审批）**：仅 `GET https://www.okx.com/api/v5/market/history-candles?instId={instrument}&bar={period}&limit=100&after={cursor}`，一条轨道一页，`after` 用已封存最老闭合 open 的毫秒值，须验证响应严格更早。参数和仅向旧页分页的守卫取自固定仓库的 BARS 合同；未探查在线接口。

| period | instrument（各一页） | after | 原始档案缺口 / 目标 |
| --- | --- | ---: | --- |
| 1H | ETH-USDT-SWAP、BTC-USDT-SWAP | 1794348000000 | 最少接缝相邻的 53 根闭合 |
| 4H | ETH-USDT-SWAP、BTC-USDT-SWAP | 1793275200000 | 同上 |
| 1D（UTC+8；不是 1Dutc） | ETH-USDT-SWAP、BTC-USDT-SWAP | 1786118400000 | 同上 |

单并发、至少 1 秒间隔、禁止重试、重定向、代理、备用域与账户调用。总计最多 **6 次 GET、600 条原始 K 线记录**（包括可能被排除的未闭合条目）；每个响应接受的正文上限 **262,144 B**，六份正文最多 **1,572,864 B（1.5 MiB）**；如采用固定 collector 的 cap+1 探测，单次读最多 **262,145 B**，合计最多 **1,572,870 B**，越界拒收。该上界仅针对应用层读出的正文，不含头部、TLS、TCP、DNS 或重传，不是双向总传输或物理 wire 上界。审批应另明确全局预算、计量器、有效期、Collector Root 和失败消费口径；预算/计量/有效期不可证、假定不符、数据少于 53 或无法接缝即停止，不加页。新增页标记 `HISTORICAL_IMPORT` / `RESEARCH_IMPORT_UNVERIFIED`，只在独立研究副本做裁剪和映射，保存实际接收时间，不覆盖旧记录。原始 99 并非冻结库中已有 99；库中仅有 3，按回放口径需另映射 96 条存量加 53 条新增，合计 149 条待映射。

这 6 页只能补当年档案前端，不能恢复今天的 TTL。初次前瞻的窗口与后续 cadence/额度须另外授权；以 cap=100 粗算六轨完整冷启动至少两页/轨、12 次尝试上限的候选，而实际能否获得连续窗口、所用旧柱是否仅属回填、以及后续采样与真值预算，须另行批准和核验。不得把历史页改标 DIRECT 以满足 Step05。

## 前瞻证据的实际启动门槛（尚未启动）

1. 从正式批准生效且实际执行端通过核验的时点开始。用外部可信渠道发布批准者身份、角色及公钥指纹、授权范围/端点/预算、执行端、发放 UTC、有效期、撤销状态、批准记录 ID 和内容 SHA256；审阅者与采集/发行者分离。调用方自行 hash 文档不构成独立批准。
2. 每份响应封存原始字节、receipt key、SHA、请求和接收时点、状态、HTTP Date、来源角色、合约、周期和失败/字节预算。通过独立外部时间见证记录 manifest 哈希及其 UTC，记录批准摘要独立分发，留存不可回写的可见性证据。接收时钟不是官方首次发布时间；无可靠出版证据保持 NULL。
3. 冻结发行包 `vintage_id | issued_at | instrument | horizon | target | TRADE anchor | Step04 asof | input/feature/source SHA | model version/SHA | config SHA | raw manifest SHA | review SHA | calibration SHA | abstain_status`。在发行时固定封存并取得外部时间凭据，目标须在发行后；不能给曾经回填的输入补签为当时已有。固定代码的 review 根必须来自独立可信渠道，与请求参数分离。
4. 预登记每期限的训练、校准及未来评分分组、时间窗口、最小样本依据、基线与不确定性。训练真值在拟合前成熟；校准 vintage 在拟合后发行、真值在审核前成熟；未来评分组独立且真值事后自然成熟。所有旧 99 根与补采历史页只供回放；当前无实质性样本、真实效果仍不可算。不使用合成数据补位。

## 其余门禁：存量观测与未来判定

| 检查 | 存量验证结果 / 准入裁决 |
| --- | --- |
| Step03 宏观依赖 | 档案 `external_macro=0`；无 Step03 宏观数据及各来源独立收据。默认 OPTIONAL 缺失可 DEGRADED，不是完整 READY；指定 REQUIRED 时缺失应阻断，DISABLED 不补零；不得照搬往次 Treasury/日历烟测许可。 |
| schema、窗口与价格基础 | 存量 schema v2 不能用冻结 Bus(v4) 直接通过；不迁移旧库。只独立只读映射，六轨每轨原始 99/152 且库内 3/152，实际评估未运行、不得宣布 READY。只允许 TRADE，核对 UTC+8 日界、收盘、连续性及修订；15m/1Dutc/未闭合不计入。 |
| 接收时钟 | 六页 request_start≤received、HTTP Date 与 received 最大绝对偏差 0.894749 秒，归档时钟检验通过；与未来发行见证无直接绑定，历史 PIT 未证实。 |
| TTL / 心跳 | 在档案最后接收时点 `2026-11-15T01:10:59.127001Z`，六轨历史 heartbeat 状态、时间及同 raw ID 映射可核；只证明当时存档的时钟比较。归档 heartbeat TTL 4,500/15,300/87,300 秒；冻结 bar TTL 7,380/28,980/172,980 秒（1H/4H/1D）。至 11 月 18 日 UTC 均过期，补更老的页不刷新。真实门还需最新心跳为 REAL/DIRECT、审核 pin、轨道、已核验且当时可见的 last_success；无此证据不放行，更新失败不回退到旧健康记录。 |
| 来源等级与外部批准 | raw BLOB hash 和数据映射已核，标签 `REAL_OBSERVED_UNVERIFIED` 不等于历史可见；独立 review pin 未取得。历史页不得当健康心跳，也不得当 Step05 的直采输入。 |
| 发行 / 真值 | 原库 `vintages=0`、`vintage_results=0`；没有开始真实前瞻发行，没有训练或校准评分。 |

只新增本目录下的证据脚本、固定摘要与此说明。无生产源码/冻结数据库/工作流改动，不触发 CI，不接入账户，不下单，不进入 Step06。保持 `PIT_VALID=0`、`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`。交 Chat 独立审计。
