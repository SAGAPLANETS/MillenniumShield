# 《千禧年之盾完整版》｜Work 执行任务书｜Issue #4

**正式任务**：[GitHub Issue #4](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/4)

**Chat 独立审计前置结论**：Issue #3 代码/合成发行独立PASS，真实数据准入不能PASS。审计报告：[CHAT_INDEPENDENT_AUDIT_ISSUE3_20261114.md](CHAT_INDEPENDENT_AUDIT_ISSUE3_20261114.md)。

# 《千禧年之盾完整版》｜W8 Issue #4 Work 定点修复与真实发行准入重验

**阶段**：Issue #3 Work提交 `2a53636a2b23a4fbd48f22210d565e65e1212b50`，Chat独立审计结果：离线隔离候选PASS，真实发行准入不予放行。审计报告：[CHAT_INDEPENDENT_AUDIT_ISSUE3_20261114.md](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/dev/w8-live-forward-20261114/development/w8/CHAT_INDEPENDENT_AUDIT_ISSUE3_20261114.md)。

**工作分支**：从 `dev/w8-live-forward-20261114` 的 Chat 审计提交之后创建 `dev/w8-issue4-gates-20261114`。严禁修改`main`、`releases/latest.json`、正式发行`20261113.3`、冻结W7/W8 Bridge/账本父件。

## Work本轮必须真正交付的3项整改

### P0-A｜外部审阅信任根——不得自批准
- Issue #3`reviewed_capture()`接纳本地伪造审阅ID（`UNVERIFIED_FAKE_REVIEW`）、假批准编号（`UNVERIFIED_FAKE_APPROVAL`）与调用者自己计算的`--review-sha`；Chat实测返回`SELF_AUTHORED_REVIEW_ACCEPTED_WITHOUT_TRUSTED_ROOT`。保留独立完整性哈希校验，但**独立合法授权必须验证来源**。
- 设计并落实能审计的独立可信通道或密码学凭证校验。批准主体身份与信任锚必须由独立于源数据及CLI传参的受控来源确定；本地任意文件+其自算SHA不足以放行。若外部可信根还未接入，则**真实issue必须DENY**，但允许合法明确的合成测试签名流程。不得在仓库写真实私钥或假造外部批准。
- 要有正负测试：离线专用测试签名与固定测试公钥验证通过；任意自签审批编号、自带SHA、错签名、换scope、重放、改原始字节均拒绝；证明“测试密钥”不能解锁真实发行路径。

### P0-B｜真实历史规模性能与发行时序
- 真正用冻结 `x.b.data()[:2]` 的 **ETH/BTC各4383根**历史输入，配独立构造（明确标`SIMULATED_NEW_CLOCK_NOT_MARKET_DATA`）的近当前99条闭合1H两资产输入，跑 `roles.build→五期限prediction→finalize_issue_clock` 测定墙钟、CPU、峰值内存、每期限耗时、截止时刻剩余可用窗口。Chat对此路径的测试曾准入通过但在受控执行时限内未完成，不能凭1728根合成35.89秒宣称真实历史规模SLA通过。
- 如果超出预算，做不改变计算合同的有界缓存、预计算或计算重用；与冻结原算法比较相同数据下五期限预测、训练数据ID、状态、证据哈希。优化不许通过削减训练样本、删柱、放宽新鲜度、修改模型输出或冻结账本。出现不可兼容时明确FAIL并保留性能证据。
- 现行：300秒收据延迟、600秒锚点新鲜度、60秒发行窗口、五期限全有或全部弃权、禁止回填历史，全部保留。

### P0-C｜公共行情接入与阻断分类必须有实际证据
- `probe` 当前将 `NO_EXTERNAL_ACCESS` 写成预设文本，未实际读平台策略、未GET。改为 `NETWORK_ACCESS_UNVERIFIED/NO_PROBE_PERFORMED`，除非有来自执行平台的可核验网络策略记录/拒绝事件；`PUBLIC_ENDPOINT_BLOCKED`只可用于**真正获准发出的**HTTP/TLS尝试及其完整错误证据。
- 搜索可用且合规的独立受控执行端（例如已允许的GitHub Actions只读受控作业或另一获准采集环境）；**只在取得适用的操作许可和实际访问能力后**，发双资产合计不超过2个GET，保留完整原始响应、时间、证书/状态/头/哈希、独立审阅签名与source身份。不能用`web`价格快照、搜索摘要、旧Windows响应、合成K线代替当时的真实原始HTTP响应。不得绕过真实网络策略、使用反限制代理或用户账户交易权限。
- 如果本轮确实没有获准端，提交可运行的隔离collector契约和能力差异证明，出口状态`UNVERIFIED_OR_NOT_AUTHORIZED`，**不要虚构一个网络错误**。不得要求老师手动跑Windows脚本或搬运ZIP。

## 必须提交的验收成果
1. 开发分支SHA、最小补丁、明确 before/after 源SHA、冻结31项哈希，所有真实执行的脚本/stdout/stderr/exit code和单测清单。复跑原Issue#3 **8/8**、DATA02 **8/8**、Issue#2离线范围必要回归。
2. 伪造审阅负控必须**在修复前复现接纳、修复后在真实issue入口拒绝**，并给出独立来源的可验证根。若缺真正来源，报告真实准入`DENY`而非PASS。
3. 完整4383×2历史规模性能日志及确定的准入结论；若难以完成，给出函数级profile和可执行下轮定点修复，不重写W7。
4. 如真实GET获准成功：保留两资产原始body/receipt/审核链及在当时发行的五个vintage ID/ledger checkpoint/目标时间；无则如实填0。**绝不可在11/14倒签11/13或9月合成发行。**
5. 交付文档：`development/w8/WORK_DELIVERY_ISSUE4_FOR_CHAT_AUDIT.md`，按 `PASS/FAIL/BLOCKED` 逐项列证据；在GitHub Issue #4回复真实SHA和报告路径。

## 项目安全边界
`PIT_VALID=0`; `REAL_ACCOUNT_VALIDATED=NO`; `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`; `FORMAL_TRADE_PERMISSION=DENY`; `AUTO_TRADE=PROHIBITED`。只读研究，不操作账户，不下单，不修改生产版本。任何合成演练 `SYNTHETIC_REPLAY` 不得提升为真实发行。

**交接纪律**：Work编码和自测→返回证据→Chat独立审计→根据结论下发Work后续工单。不要只写计划，不要回传没有测试的PASS，不要求用户手工操作。

---

**Work最终返回**：新开发分支、实际代码提交SHA、真实测试数据和 `development/w8/WORK_DELIVERY_ISSUE4_FOR_CHAT_AUDIT.md`；交Chat进行下一轮独立验收。保留Issue #3工作证据，严禁将创建Issue #4说成Work已执行。
