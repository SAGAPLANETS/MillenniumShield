# Issue #8 后续 · Work → Chat 独立审计

开发分支 `dev/a6-attribution-hardening-20261115`；基线工单提交 `2e2f2c0c57df36332879696947087ab78486916e`；新增提交 SHA 见本报告的 GitHub 固定链接。未改 main、正式 20261113.3、冻结 P0/A6、S1 或 W8 核心，未合并 PR #9。

| 项目 | 裁决及实际证据 |
|---|---|
| 既有 CI | **PASS（既有）**。Run 43632024540 / job 132560528288，10 项与原回放通过；下载 Artifact 14128875605、ZIP 校验与 SHA 见 `prior-artifact.*`；原始测试/回放日志已提取。不是本轮新增成果。 |
| 新增路径与期末对照 | **PASS**。两方向各 7 秒级报价帧、三个已验证成交；测试涵盖成交时间、价格不可达、错误 maker 凭据、流动性、累积超量及负库存。独立权益 147U 与已知费用齐全账本吻合；删去 1U 费用后独立差额 −1U，内部残差仍 0。 |
| 订单与费用对抗 | **PASS**。新增 6/6；现有 10/10（组完成后重开改为更具体拒绝码）。有订单上限时同订单多 fill 累加校验；既有缺少订单上限的稀疏夹具仍研究限定。重复费用拒绝，合法迟到费用继续入账；历史提现后因补记费用形成的 3U 差额明确保留，不回滚旧提现。组内 FIFO 成本独立核对。 |
| localhost 工作台 | **PASS**。实际 HTTP 首页/API/CSS 200；原回归 7/7（含非 loopback、Host 403、写入类 405、路径/哈希/HTML 防线）。S1 合成心跳、W8 五期限 ABSTAIN 和 A6 同屏，进程退出码均 0。 |
| 完整 checkout | **BLOCKED / NOT_TESTED**。Git 远端需要凭据，未尝试绕行；通过 GitHub 恢复工单固定版本的相关源码并以 Git blob 比对，在本工作目录实际运行全部相关测试。既有 GitHub CI 是完整 checkout 的旧基线证据，不冒充新提交 CI。 |
| 真实账户与交易所对账 | **BLOCKED**。独立权益参考是分离、手算、固定 SHA 的合成对照，非真实账户独立凭证；交易所对账 `EXCHANGE_RECONCILIATION_UNVERIFIED`。真实市场/交易请求、真实订单均 0。未测试强平或正式部署。 |

**连续夹具的含义。** 一秒一帧的确定性合成盘口。Market 在提交帧按对手最优价、受显示数量限制；post-only 在提交时不得跨价，后续必须有同价同向对手主动成交印记并受印记与深度预算约束。假设无排队在前，不模拟市场冲击或毫秒间路径。LONG 最先发生在 950 附近的买入，再于返回时卖出；SHORT 先在高价开空，再在低价回补。都为 50U 毛利、3U 费用、47U 净利。旧 18 组锚点与 W6 警示保留 `SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF`；新验证器不把它们提升为真实可成交。独立权益参考按 100 + 50 − 3 = 147 手工设定，与事件文件分离、锁定来源、账户范围、目标时点、净流入、仓位和 mark；不接受自带 SHA 提升来源。内部闭合标记 `APPROVED_INTERNAL_IDENTITY` 只适用于已提供字段，漏费反例见 [reconciliation.json](evidence/issue8/reconciliation.json)。

**追加观察。** [独立口述夹具](fixtures/contributions.json) 将 60→72→84→96→108U 分成四次 +12U。早期约 0.0643；72/84 未提供单格收益；96U 约 0.111；108U 约 0.128–0.129。展示标注 `USER_REPORTED_UNVERIFIED`，不计入事件账本。初始格距、成交价差、费率、可用订单保证金、预留额、合约乘数和取整规则都可能影响观察结果。缺各阶段同口径的资金和成交明细，不能推出单格张数翻倍，也不能确认调整方式或收益归因。

**复跑：** 仓库根执行 `bash development/a6/replay_issue8.sh /new/evidence`，使用随仓既有冻结夹具。新增执行路径只需 `python -I -B development/a6/tests/test_validation.py`。原始 stdout/stderr/exit、[同屏 API](evidence/issue8/coexist.http)、[首页](evidence/issue8/homepage.http)、[HTTP 全套](evidence/issue8/http)、[逐步对账](evidence/issue8/steps.csv)、S1 JSONL 及 SHA 清单均在 `evidence/issue8/`。当前范围无最终失败用例；克隆失败原始记录保留。

保持 `PIT_VALID=0 / REAL_ACCOUNT_VALIDATED=NO / PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED`。交 Chat 独立复审，正式发行 HOLD。
