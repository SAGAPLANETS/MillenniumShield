# Issue #8 · A6 归因可信性修复｜Chat 实际修改交接（2026-11-15）

**来源**：Issue #7 Work `94e2ea31727348c9201d71366e9b62a8ffa5496f` → Chat 审计 `37698752180ead971568338cdcb3fbee914b06da` → Gemini 第三方审阅（无私有仓库源码访问）。本分支从已审计提交建立，只改 `development/a6/` 与 `development/w6/`。

## 已提交的实际开发改动（非纸面建议）

1. `development/a6/grid.py`：将未配对收益从 `total-grid` 倒挤改为未完成组已实现收益 + 未完成组显式手续费 + 未平仓浮动收益 + funding **分项独立累加**，并检查已完成/未完成两类毛收益、手续费合计及内部 residual 一致性。新输出明示 `residual_scope=INTERNAL_EVENT_LEDGER_ONLY_NOT_EXTERNAL_RECONCILIATION`，避免零残差伪装官方账户对账。
2. `grid.py`：已完成利润提现做累计上限约束；减少保证金/提取收益若使内部模拟权益非正则拒绝，并明确 `solvency=UNVERIFIED_NO_MAINTENANCE_MARGIN`。这不是实际强平或维持保证金计算。
3. `grid.py`：显式输出 `market_path_assurance=SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF`、分项归因、未出现手续费的成交数、完成组之后费用修订数；保留原禁令与 `ACCOUNT_NOT_VALIDATED`。
4. `development/w6/workbench.py`：对原锚点 `1000→950→1000` 增加明确说明：它只是稀疏 PRICE_MARK；夹具可能含 1020 等锚点外模拟成交，**没有通过可执行成交路径验证**。保留只读 GET-only、不修改冻结算法。
5. `development/a6/view.py`：W6 JSON 暴露内部残差范围、稀疏路径证据限制、无真实维持保证金资料的保证金真实性限制。
6. `development/a6/tests/test_grid.py`：新增四项负控方法：18组全步分项一致性和证据界限、重复累计提取、负权益提款、完成组超额重开。保持原 6 项测试和既有fixture byte PIN，不绕过哈希。

## 本次未完成／必须保留的严格状态

- **TESTS_NOT_RUN_BY_CHAT**：本轮通过 GitHub 连接器直接编辑与复核代码，没有在与 GitHub 提交逐字节一致的完整 checkout 上实际启动 Python test_grid 或 localhost HTTP。故不能宣称新增测试 PASS、旧 6/6 或 7/7 新分支回归 PASS。
- **PRICE_PATH_EXECUTION_UNVERIFIED**：没有捏造中间逐笔真实市场行情；保持旧演练fixture及其哈希，虽然明确标记证据不足，但不能将旧18组称作真实可实现的价格返航路径。必须以后续获证实的连续行情和明确订单条件重新生成可执行路径 fixture。
- **REAL_ACCOUNT_BLOCKED**：无授权、认证的OKX账户独立成交和权益快照，不存在真正的未归因外部差额证明。`unattributed_residual` 此轮依然只是内部事件数据校验值。
- **MARGIN_LIQUIDATION_NOT_TESTED**：负权益提款拒绝只说明局部财务模型边界，尚未证明真实维持保证金、资金费账单及强平算法等价。
- **INHERITED_FROZEN_NOT_RERUN**：冻结A6网关、W8 31项和W6 localhost全套未经本轮独立重跑。

## 后续Work必须执行和补齐

在本分支上运行 `python -I -B development/a6/tests/test_grid.py`、`bash development/a6/replay.sh /new/issue8-evidence`，保留完整stdout/stderr/exit与Git commit源字节SHA；执行原字节 localhost HTTP 7/7 和 `coexist.py`；确认 `view.py` 的固定旧夹具哈希仍通过。若失败须在新提交定点修复并保留首轮失败日志，不可以仅称成功。

额外实装：连续可核验合成行情/限价订单/触发时序约束（区分taker与maker、滑点与价格可达性）、账本独立权益快照差额、迟到费用与重复fill边界，以及60→72→84→96→108U阶梯投入的**显式未核验用户观测**研究输入。不能把一组特殊夹具误导成收益保证。

**当前裁决**：CODE_CHANGED / NOT_TESTED_DYNAMIC / OFFICIAL_RECONCILIATION_BLOCKED / RELEASE_HOLD。不得合并main、变更20261113.3或启用交易。

`PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`.
