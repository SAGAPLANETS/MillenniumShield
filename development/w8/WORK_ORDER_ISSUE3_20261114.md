# W8 Work 执行单｜Issue #3｜2026-11-14

正式交接入口：https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/3

# 《千禧年之盾完整版》｜W8 下一轮 Work 执行单

**前置**：Issue #2 修复提交 `77f8e5bb24faa12d22b5b93576d6811e96ce1663`，Chat 独立离线验收 PASS。审计报告：https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/dev/w8-gemini-redteam-20261114/development/w8/CHAT_INDEPENDENT_AUDIT_ISSUE2_20261114.md。冻结正式发行 `20261113.3`。

## 目标
**从已验证的候选代码走到第一份真正“当时发行”的ETH/BTC五期限预报**；解决安装/运行入口未接入候选与真实只读行情/回执缺失这两项问题。若当前Work环境不能访问合法公共行情，必须交出可复核的外部阻断证据与完整可运行候选，不可拿“未来再运行”替代交付。

## 范围（严格、可验收）
1. 在新开发分支 `dev/w8-live-forward-20261114`（从已审计Issue#2源码延伸）实施，**main与releases/latest.json绝不修改**。来源候选 `development/w8/candidate/roles.py` SHA256=`c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd`。建立**可执行且可复现的隔离候选一键入口**，必须实际调用这一版，不得继续调用正式.3或绕过它；证明源与冻结31项依赖哈希。
2. 对真正的 ETH-USDT-SWAP、BTC-USDT-SWAP 两资产1H闭合K线执行**仅只读、最小次数、合法获准的**市场数据采集。需拿到每次请求的URL、请求/响应时刻、原始响应字节、HTTP状态/头、body SHA256、closed-bar及资产身份。只允许明示合法的公共读接口；不接触用户账户、密钥、下单权限，不绕过交易所或托管环境限制。平台本身可通过何种工具访问应先做能力检查；“项目自己写的本地软件门禁”不能自动等同于外部法律禁止。原有Windows原生观测器不应被暗改为Linux即通过；必要时实现**独立的Linux/Work只读候选适配器**，以严格证据语义进入DATA01，全部隔离。
3. 严格按 `raw→receipt→DATA01.normalize/import_capture→W8_DATA_02.roles.build→Bridge五期限→finalize_issue_clock→W8VintageLedger` 实跑。训练用合法可用的历史研究数据，不冒称有历史PIT；至少99根新鲜闭合1H用于两个资产一致的当前特征；有缺柱/未闭合/时间不同步、锚点过期则**ABSTAIN或FAIL-CLOSED**；不改变300s收据延迟/600s锚点过期规则。
4. 必须在**真实发报当时**写不可变账本，不得把11/13旧Windows GET或9月合成时钟回填成真实vintage。用户可读标题必须准确写“下一整点开始的未来1/3/6/12/24小时”，并且不将 `direction=ABSTAIN` 藏起来。五期限估计和状态完整披露，不做未经证明的加仓或多空交易建议。
5. 自然到期评分另立时间合约：只在真正到期后且拿到独立未来原始响应、核过身份时运行；未到期明确输出 `NOT_MATURE`；`forward_score_admitted=False` 仍禁止宣称正式真值评分或向正式评价账本入库。若本轮真实vintage诞生，保存未来评分的绑定键和可复用只读采集指令，不要求用户手动运行Windows。
6. 性能/内存：测量两个市场GET、DATA01、训练、发行和账本总耗时，确认在600秒发报新鲜度内；必要时优化已有缓存，但冻结模型/账本不得改写。
7. **如果客观外部阻断**：单独记录 `NO_EXTERNAL_ACCESS` / `PUBLIC_ENDPOINT_BLOCKED` / `MISSING_EXPLICIT_PERMISSION` / `NATIVE_PLATFORM_MISMATCH` / `MISSING_ORIGINAL_RECEIPT` 的确切类别、调用阶段、真实报错及替代执行路径；输出完整的隔离候选运行器与模拟负控。不能把“没找到旧Windows原始回执”作为新实时读接口的唯一停机原因，也不能编造成功结果或要求用户下载ZIP来继续开发。

## 不可变安全边界
`PIT_VALID=0`, `REAL_ACCOUNT_VALIDATED=NO`, `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`, `FORMAL_TRADE_PERMISSION=DENY`, `AUTO_TRADE=PROHIBITED`。纯研究/只读，禁止自动交易、账户权限变更、伪造外部批准或绕过真实访问控制。**不能为了“实时PASS”删除时序、哈希、收据或不变账本保护。**

## Work必须提交给Chat
- 新分支 SHA、对应的可执行候选入口、最小源补丁（若有）、测试脚本和完整 stdout/stderr/exitcode；源/冻结模型/账本 SHA。
- 原始真实行情HTTP证据，或准确可复核的外部阻断证据（无真实数据时不能拿合成截图或旧历史替代）。
- 逐期限`1/3/6/12/24H`真实`vintage_id`/ABSTAIN、发行时间、目标起止、实际账本checkpoint/读回、性能数据；未完成的写零。
- `development/w8/WORK_DELIVERY_ISSUE3_FOR_CHAT_AUDIT.md`，按 `PASS / FAIL / BLOCKED` 逐项清楚报告，所有声明必须能从日志复核。
- 未经过Chat独立复审，正式生产版本仍冻结。

**流程**：Work真实实现自测→返回commit和交付文件→Chat独立审计→定点修复或下一步（S1持续监测/W6整合/宏观长期天气），绝不跳级。

---
提交验收：Work返回具体代码提交 SHA、完整日志与 `development/w8/WORK_DELIVERY_ISSUE3_FOR_CHAT_AUDIT.md`，由 Chat 独立复审；本工单不等于Work已经启动。
