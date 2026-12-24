# Chat 独立审计裁决 — Issue #8（2026-11-15）

## 被审计对象及审计边界

- Work 原始交付：`95275165e5ebab27708374dba9a5add6dddc2119`，报告 `development/a6/WORK_DELIVERY_ISSUE8_FOR_CHAT_AUDIT.md`，原始证据 `development/a6/evidence/issue8/`。
- 原始工单基线：`2e2f2c0c57df36332879696947087ab78486916e`。
- Chat 在审计期间额外提交 CI 入口修正 `a1149eb7d8509966de279d2bd4a035b158c11397`，仅修改 `.github/workflows/issue8-audit.yml`，将旧 `replay.sh` 改为 `replay_issue8.sh`。**这属于审计者额外执行的开发修改，不能混作 Work 原交付，亦不能据此宣称在本地复跑了 Work 代码。**
- Chat 直接读取 GitHub 指定 SHA 源码、回放器、测试和日志；核对 PR #9 为 draft、未合并；直接读取 GitHub Actions Job 日志。未在 Chat 自身主机上完成独立的全仓源码执行，也未接触 OKX 真实账户。

## 审计结论

**ISSUE8_OFFLINE_ENGINEERING=CONDITIONAL_PASS；RELEASE=HOLD；NEXT=WORK_ORDER。**

| 检查项 | 裁决 | 核据与精确定义 |
|---|---|---|
| Work 固定提交/分支 | PASS | `95275165` 相对工单基线增加1个提交；PR #9 draft / unmerged。 |
| A6 原账本 | PASS（离线） | Work 原始 `ledger.stderr` 显示10/10，exit=0；GitHub Actions Run `43632677089` 与 `43633778154` 对固定头提交分别执行既有账本测试，成功。 |
| 新执行验证 | PASS（确定性合成环境） | Work `validation.stderr` 显示6/6、exit=0；GitHub Actions 新运行 `43633778154` 通过调用 `replay_issue8.sh` 加入新验证入口。LONG/SHORT 均有7帧、3个 fill、模拟总 PnL 47U。不是真实交易可成交证明。 |
| 独立合成权益 | PASS（模拟基准） | 独立参考 `reference_equity.json` 为147U。完整账本为100+50-3=147；去掉1U费用后 `external_minus_internal=-1`，`internal_residual=0`，有效暴露内部恒等式无法发现的漏记。参考与模型同一研究项目管理，不代表交易所独立账单。 |
| 订单、费率与库存 | PASS（覆盖的测试） | 订单累计超量、重复费用、迟到费用、FIFO、负库存、越界盘口等现有断言成立。合成 order book 的零排队前置假设限制可执行性。 |
| HTTP / S1 / W8 / A6 | PASS（localhost 演练） | Work `inherited.stderr` 7/7、exit=0；`coexist.exit=0`，确认只读页面与合成心跳/五期限 ABSTAIN 协同。非外部部署。 |
| Work 完整 checkout | BLOCKED（Work 环境） | Work `checkout.exit=128`，缺认证；不得改写为成功。GitHub CI `actions/checkout@v4` 成功，是**另一执行环境**的成功。 |
| OKX 实盘权益、成交/费用真实性、清算模型 | BLOCKED / NOT_TESTED | 无原始交易所账户状态、逐笔成交、资金流水及强平证据；禁止用模拟47U收益推断真实收益。 |
| 冻结资产及正式交易权限 | HOLD | GitHub比较确认本阶段提交未直接改 `main` 或正式发行；未做独立完整发布资产哈希清查。正式放行仍 DENY。 |

### 发现及限制

1. **CI验收缺口已经修补，但归属需分清。** Work 提交时没有新 CI；Chat 审计期间补充 CI 调用 `replay_issue8.sh`，提交 `a1149eb7`。在 Run [43633778154](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43633778154) 里，Job `132565997231` 成功，原始 artifact `14129053395`；该运行执行完整 repo checkout、10项账本和完整 replay（包含6项新验证与7项 HTTP）。后续所有工程验收以这次修正后 CI 为准，不将其归入 Work 原始提交的成绩。
2. **成交模型保证边界是有限的。** `validation.py` 用一秒一帧的合成最优报价、已知打印、可见深度，并明确采用无前置队列、无冲击/延时假设；它证明的是*给定人为盘口和订单印记，记录可在假设下复核*，不是实盘市场可达性。旧稀疏 MARK/1020 fill 不得升级为已验证路径。
3. **独立合成权益可检测漏费，不等于 OKX 对账。** 147U 参考为受 SHA 固定的模拟外部控制数，不能因为 `APPROVED_INTERNAL_IDENTITY`、`SYNTHETIC_REFERENCE_MATCH` 就将 `REAL_ACCOUNT_VALIDATED` 改为 YES。
4. **旧研究夹具仍允许缺订单额度的历史记录。** `grid.py` 中 `GRID_ORDER_FILLED.order_qty` 可选；新增验证样本有明确订单额度。不可把旧18组场景的订单数量、可成交性当成已验实。
5. **用户口述记录滞后，需隔离不同策略运行。** Work 夹具只到60→108U。后续用户报告上一轮 SHORT 追加至120U、单次配对约0.140U，跌破下限停止；之后另起一轮 SHORT：60U，区间1800–2030，25格，单次配对约0.0931U。均为 `USER_REPORTED_UNVERIFIED`，不应混入既有事件账本或据此计算真实净值。原口述从96U与108U的观察仍按原记录，不擅自填72/84U数值。
6. **收益优化不得冒充已回测。** 用户真正目标是净日收益和足够的日配对频率的约束最优化；单靠7U与9.2U格距的两次口述单格利润，不能识别行情导致的成交频率，更不能认证9.2U为全局最优。

## 红线

`PIT_VALID=0`；`REAL_ACCOUNT_VALIDATED=NO`；`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`；`FORMAL_TRADE_PERMISSION=DENY`；`AUTO_TRADE=PROHIBITED`。

本报告是 Chat 独立源代码/证据审阅与 GitHub 已完成测试运行的审计结论。**下一阶段的全部新增开发必须重新交给 Work，Chat 不得再混同开发与审计身份。** 下一工单：`development/a6/WORK_EXECUTION_ORDER_POST_ISSUE8_20261115.md`。
