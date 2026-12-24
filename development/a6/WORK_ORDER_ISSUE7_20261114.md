# 千禧年之盾完整版｜Work正式执行单｜Issue #7

**GitHub Issue**：https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/7

**Chat对Issue #6的独立审计**：[development/s1/CHAT_INDEPENDENT_AUDIT_ISSUE6_20261114.md](../s1/CHAT_INDEPENDENT_AUDIT_ISSUE6_20261114.md)。结论：S1有界合成9周期及状态适配器离线PASS；S1真实市场/BTC/送达及W6完整原字节HTTP独立验收仍缺。正式发行`20261113.3`保持冻结。

# 《千禧年之盾完整版》｜Issue #7｜A6 合约网格收益归因、追加资金与返航情景（只读）

**前置**：Issue #6 Work提交 `00a37baac121e23fbc4c52f00f744bb01001a466`，Chat已经独立重跑**完全匹配SHA256的S1运行器**、冻结S1包的3+6九周期和**同字节S1状态适配器**六项负控；S1有界合成运行准入PASS，真实市场与设备送达仍未验收。审计报告：[CHAT_INDEPENDENT_AUDIT_ISSUE6_20261114.md](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/dev/s1-runtime-w6-20261114/development/s1/CHAT_INDEPENDENT_AUDIT_ISSUE6_20261114.md)。正式`20261113.3`冻结。

**本轮目标**：让A6/W6能解释合约网格**为什么价格回到初始开网格价格，未配对收益仍可为负，以及增加本金后配对收益与未配对风险如何共同变化**。新增有真实业务意义的收益归因与对照工具，不能只是把上轮S1合成回放重复一遍。

## 权威业务定义先对齐
以OKX《Futures grid bot FAQ》官方说明为术语基准：https://www.okx.com/en-gb/help/futures-grid-bot-faq （2026-09-14更新）：
- `Grid Profit`是完成买卖配对形成的净网格利润；
- `Unpaired PnL = Total PnL − Grid Profit`，包括未平仓浮盈亏、资金费、部分手续费及特殊成交价差；
- `Total PnL`是考虑策略权益和投资/追加保证金/减少保证金/已提取网格利润后的总收益；
- 投资额、实际投入保证金`Actual margin`与预留保证金`Reserved margin`不能混为一谈。若市场/合约类型、交易模式导致细项公式不同，必须在接口输出`FORMULA_PROFILE`与`MISMATCH`，不得编造官方完全一致。

## 开发边界与分支
- 从经Chat审计的 `dev/s1-runtime-w6-20261114`（含审计报告）新建 `dev/a6-grid-reconciliation-20261114`。
- 只读离线研究，不接OKX账户/私钥、**0市场GET/0 POST/0交易**。不修改 `main`、`releases/latest.json`、正式 `20261113.3`、冻结A6/P0/W7/W8/S1算法。
- 复用本地已保存的冻结P0/A6源码及历史演练证据；原件没有就报告`MISSING_FROZEN_SOURCE`，不得伪造为真实账户成交回执。
- 用现有`development/w6/`只读服务增设单独A6网格收益归因卡片/API字段（无交易按钮）。

## 必须实装的核心
1. **事件账本**：逐笔读取schema化的`BOT_START / GRID_ORDER_FILLED / FEE / FUNDING / ADD_STRATEGY_INVESTMENT / ADD_MARGIN_ONLY / REDUCE_MARGIN / WITHDRAW_GRID_PROFIT / PRICE_MARK`离线事件。包含UTC时钟、合约、方向LONG/SHORT、合约面值或乘数、实际成交价/数量、订单ID、网格组ID、手续费、资金费。用Decimal进行精度和币种处理，输入输出哈希、重复事件拒绝、时间倒序及未来事件fail-closed、仅保留严格最小市场证据。不把杠杆直接乘到同一仓位的价格损益上。
2. **损益对账**：清楚区分`total_pnl`、`completed_grid_profit`、`unpaired_pnl`、`open_position_unrealized_pnl`、`funding`、`fees`、`unattributed_residual`、`open_position_qty`与加权成本。**严格校验总收益=网格收益+未配对收益（同定义同时间）**，不以浮亏代替整个未配对收益。若只有订单簿无权益快照，不能声称与OKX显示的`Total PnL`完全对账，须标`INTERNAL_RECONSTRUCTION_ONLY`。
3. **区分追加方式**：a)单独追加保证金不改订单量（`ADD_MARGIN_ONLY`），不得凭空生成盈利/亏损；b)追加策略投资而调整后续网格量（`ADD_STRATEGY_INVESTMENT`），须在实际成交事件发生后才改变仓位/浮动损益；c)策略参数改变/订单重排时明确记录，不得假装原始开仓价和均价不变。
4. **价格返航情景**：基准`1000→950→1000`，分别LONG与SHORT、无新增仓/有新增仓、1次配对/多次配对、资金费和成交价偏差、partial fills等。展示即使最终价格相同，仓位成本和未配对收益可不同；配对收益足够时**总收益可能仍为正**，但不能保证覆盖浮亏。以同一行情路径分别对比未加资/仅加保证金/增加策略订单量，输出逐步可复核对照表。
5. **A6既有五动作只读联动**：`CONTINUE/STOP_ADD/REDUCE/EXIT_NOW/EXIT_REARM`只引用经认可的场景与冻结A6结果；不得自行产生“应该加多少本金”“立刻交易”的指令，不能将虚拟返航价格当实时报价。检查投入金额、保证金风险缓冲、真实杠杆、潜在极端单边趋势风险并清楚标记`SCENARIO_ONLY`。
6. **W6只读可视化**：清楚展示配对收益、未配对盈亏、总收益、资金费、追加前后风险敞口与基准返航场景的趋势/表格；注明演练时间、来源、合约、是否真实、是否归因完整；缺真实账户一律`ACCOUNT_NOT_VALIDATED`。保留W8真实预报DENY及S1来源未验证，不变更W6 127.0.0.1/GET-only/405/CSP规则。

## Work真实验收必须做到
- **实跑**新增完整事件归因测试，至少覆盖：两个方向、三种加资方式/不加资、完整/不完整配对、费用/资金费、价格回到原点但未配对为负、已配对覆盖浮亏时总收益为正、重复ID与乱序、跨资产错账、资金流不属于利润、独立权益快照差额拒绝/解释、精度边界、伪造来源、HTML注入、无真实身份。每个输出可复算。
- 启动真正localhost W6，GET首页/API/CSS=200，GET-only、非法Host/非回环与POST/PUT/PATCH/DELETE的安全回归；确保没有任何新增写交易路径或真实价格冒充。
- 与已有S1 runtime独立共存，至少测试W6能同时显示S1合成心跳、W8五期限ABSTAIN、A6加资归因合成卡片，未提供真实账本时显示缺失与禁止交易。
- 逐项列出源字节SHA256、公式版本、引用官方定义、固定fixture、完整 stdout/stderr/exitcode、HTTP原文、前后快照；保持冻结31项/原A6父件身份、不能为了PASS改冻结算法。
- 完成交付文件`development/a6/WORK_DELIVERY_ISSUE7_FOR_CHAT_AUDIT.md`，附开发分支、提交SHA、实际测试PASS/FAIL/BLOCKED、逐行差异表、所有原始证据位置。要求脚本不依赖Work本地临时绝对路径，可供Chat原字节独立复跑。

**遗留缺口单独追踪，不以新模块掩盖**：S1现只是ETH双流最多9轮加速回放，BTC NOT_CONFIGURED、连续几天运行与真实来源/设备送达未验收；W6 Issue#5/#6原字节HTTP完整Chat独立复跑仍未完成；W8外部真源/信任根仍缺；3/7/10/20天宏观天气未交付。Issue#7只做本工单新增业务价值，不假装这些阶段已完结。

**固定安全级别**：`PIT_VALID=0`，`REAL_ACCOUNT_VALIDATED=NO`，`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`，`FORMAL_TRADE_PERMISSION=DENY`，`AUTO_TRADE=PROHIBITED`。Work完成→Chat独立审计→再下一工单；正式发布禁止越级。

---
**Work交回必须具备**：新开发分支与提交SHA、完整源/fixture、实际运行stdout/stderr/exitcode、本机HTTP原文、逐项公式和资金注入/成交归因对照表、`development/a6/WORK_DELIVERY_ISSUE7_FOR_CHAT_AUDIT.md`。随后由Chat独立重新执行，不自动合并main。

**本工单已创建，但Work未自动执行。**
