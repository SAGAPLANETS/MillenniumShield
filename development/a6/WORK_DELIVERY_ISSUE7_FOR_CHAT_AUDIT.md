# Issue #7 · A6 网格收益归因 · Work → Chat

**离线工程 PASS；真实账户对账/交易所公式等价未验收，正式发布 HOLD。** 开发分支 `dev/a6-grid-reconciliation-20261114`，基于含 Issue #6 审计的 `6fbecc01d464520e3f8eb9aa5950fc34160c32bb`。报告绑定交付提交，最终完整 SHA 见 Work 回执。

业务词义核对：[OKX Futures grid bot FAQ](https://www.okx.com/en-gb/help/futures-grid-bot-faq)（页面标注 2026-09-14 更新，术语及第 6/7 节）。未配对盈亏是总收益减净网格收益，覆盖范围不只浮盈亏。实际保证金用于订单量，预留保证金是缓冲；追加保证金、调整策略投资及提取收益在总收益中按外部资金流处理。本文只访问公开说明，不调用市场或账户接口。

| 验收项 | 实跑结果 |
|---|---|
| 事件账本及对账 | **PASS 6/6**：18 组、276 个事件逐行对账；含部分开平与部分配对、重复/乱序/未来、错账户范围、资金费/手续费、独立权益数值不符、伪造来源、精度。 |
| 真正 localhost 联动 | **PASS**：S1 本机合成进程、W8 五期限 ABSTAIN、A6 冻结五动作与新归因同时在场；首页/API/CSS 200，服务与 runner 退出 0。 |
| W6 原有 HTTP | **PASS 7/7**：无数据、坏哈希、HTML 注入、非法 Host 403、路径 404、POST/PUT/PATCH/DELETE 405、非回环绑定拒绝等。 |
| 真实账户/真实行情 | **BLOCKED**：0 市场 GET、0 外部 POST、0 交易；真实强平价不可用，没有实际账户收益或真实杠杆。 |
| 冻结 A6 网关原件 | 完整新提取 **NOT_TESTED / MISSING_FROZEN_SOURCE**（本轮工作目录）；复用 Issue #6 随仓、由前序审计核对过的原始 A6 结果字节，不重新运行 A6 风险算法。 |
| W8 31 项 | 冻结源无变更；保留 [上轮已核验身份](evidence/w8_inherited_identity.json)，本轮只验证原合成 SQLite 链，不重跑 31 项模型依赖或前瞻评估。 |

公式 `LINEAR_USDT_EXPLICIT_GRID_GROUP_V1`：仅线性 USDT 合约研究。组内按开仓先后匹配，实际平仓毛收益 = (平仓价−开仓价) × 张数 × 乘数 × 方向符号。组约定目标数量全平后，组价差与已记录手续费归为已配对净利；尚未完成的已实现价差仍归未配对。浮盈亏按仓位成本与样本标记价算；杠杆不乘进相同仓位损益。总收益 = 全部已实现毛收益 + 浮盈亏 + 有符号 Funding + 已知手续费；等于净网格收益 + 未配对。策略投入/追加保证金减保证金提取和网格收益提取均只走资金流；模拟权益减净流入等于总收益。尾行独立权益数值按同一时点精确校验，差额拒绝。缺实际账户快照、规则与真实来源，始终 `INTERNAL_RECONSTRUCTION_ONLY / MISMATCH_NOT_VERIFIED`；零残差只表示已提供事件内部闭合，未提供费用单列。仓位均价与名义/权益比例显示到 8 位；风险缓冲是**分配的预留额**，不是实际维持保证金或清算缓冲。

| 同一价格路径 1000→950→1000（多空各跑） | 期末张数 | 0 组：配对/未配对/总收益 | 1 组 | 3 组 |
|---|---:|---|---|---|
| 不加资 | 1 | 0 / -3 / -3 | 36 / -3 / 33 | 108 / -3 / 105 |
| 仅追加保证金 40 | 1 | 0 / -3 / -3 | 36 / -3 / 33 | 108 / -3 / 105 |
| 策略投资 +40，订单配置 1→2，后续有显式填单 | 3 | 0 / -44 / -44 | 75 / -44 / 31 | 225 / -44 / 181 |

金额 USDT，价格与成交皆为明示假设。策略加资当刻不改变盈亏或仓位；随后的额外逆价成交使期末 LONG 成本约 1013.33333333，SHORT 约 986.66666667，浮亏均 40。各档成交量、部分成交和成交偏差为夹具条件，不能用结果保证未来覆盖亏损；增加策略投资在 1 组情景里虽提高配对利润，却没有提高总利润。没有撮合、估价清算或实际动作建议；五动作仅在原有 A6 场景面板查看。额外单边行情可能进一步放大风险。

**复跑：** 从仓库根执行 `bash development/a6/replay.sh /new/i7-evidence`。原始输入从随仓的 Issue #6 样本解包后校验。独立账本 CLI：`python -I -B development/a6/grid.py 单个事件输入.json --sha256 <原始字节SHA256>`。W6 默认归因无数据；显式 `--grid-demo` 才展示固定演练。

**原始证据：** [逐事件前后对账 CSV](evidence/steps.csv)、[联动 API](evidence/coexist.http)、[首页](evidence/homepage.http)、[HTTP 回归](evidence/http-regression)、[S1 状态轨迹](evidence/s1-cycles.jsonl)、[W6 差异](evidence/w6.patch)。stdout/stderr/exit 与 SUMS 同目录。各代码和夹具 SHA256 见 `SOURCE_SHA256.txt`；P0-C 本地原件 SHA256 `9754556b4adf7e989c7959499c90952f579116f50efaf474a8ae27682ef5149d`；冻结 A6 输入结果 SHA256 `93a4bbbf96a3dd949ab1138f9a5b399ebda049866634c2e50ebfd6776f5f44f8`，W8 台账 `c83e9409eff819179cb5f789cd6739964e098a71b0e439667d913f40a650c4bf`。没有改冻结源、release 清单或生产入口。

S1 仍是 ETH 双流有界合成演练，BTC 未配置、真实设备送达未验证；W8 真发行 DENY；Chat 尚须独立复跑原 HTTP；宏观天气未交付。保留 `PIT_VALID=0 / REAL_ACCOUNT_VALIDATED=NO / PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED`。移交 Chat，不自动升级正式发行。
