# WORK EXECUTION ORDER — ISSUE #8 (2026-11-15)

## 立即执行，不可只做规划
仓库 `SAGAPLANETS/MillenniumShield-Updates`。锁定开发分支 `dev/a6-attribution-hardening-20261115`，锚定成功 CI 的提交 `6a8f39c57dcbf6ca1f88ae5d90c96dde364814bc`，不要改 `main`、正式发行 `20261113.3`、冻结算法或生产入口。

### 已完成的独立执行事实（不得重称未测试）
GitHub Actions workflow `Issue 8 isolated offline audit`：run `43632024540`，job `132560528288`，conclusion `success`（真实 GitHub runner，PR #9 对开发分支基线）。**精确十项 A6 单测：Ran 10 tests / OK**；`development/a6/replay.sh` 已实际运行，run step SUCCESS，包含 `coexist.py` 及原始W6 HTTP 回归（该脚本 `set -e`，各测试失败则 shell 非零）；原始证据 Artifact ID `14128875605`，大小约874 kB。以上属于 **GitHub CI 实际运行记录**，不等于 Chat 从另一独立环境再次执行源码。

### Work 具体开发工作
1. 读取 `development/a6/WORK_ORDER_ISSUE8_HARDENING_20261115.md`、当前 `grid.py`、`fixtures/build.py`、`view.py`、`workbench.py`，以及 GitHub Actions run 43632024540 原始日志/Artifact。
2. 处理仍未关闭的 P0：原 fixture 中锚点价 `1000→950→1000` 不构成充分交易价格轨迹；`1020 LONG` 或 `980 SHORT` 是未经验证的显式填单。保留其为 `SPARSE_MARK_SAMPLES_NOT_EXECUTION_PROOF` 反例，**另外**新增有完整时间/报价/委托类型/成交条件的确定性连续合成路径夹具，能独立判定路径有效/无效与 LONG/SHORT 时序。不得把此类合成夹具标为真实OKX数据。
3. 处理财务归因残余：独立外部权益快照与事件流分离并强制验证来源，注入漏报费用应产生非零独立差额；迟到手续费、同order多fill与超量成交、已完成组再开、FIFO净仓位边界分别给负控；不应要求现有合法迟到手续费一律拒绝。
4. 清晰区分 `APPROVED_INTERNAL_IDENTITY` 与 `EXCHANGE_RECONCILIATION_UNVERIFIED`；内部残差必须继续显示范围，冻结 A6 风险引擎与外部账户验证均不得伪装通过。
5. 为60→72→84→96→108U每次追加12U的用户口述历史建立**独立未验证观察夹具**，记录早期单格约0.0643、96U约0.111、108U约0.128-0.129，绝不推断每格合约数量必然翻倍，或生成虚构真实账户账单。报告数据需求、可解释因素和无法识别的因素。
6. 在完整 Git checkout 亲自执行全部单测、对抗测试、localhost HTTP、S1/W8/A6 协同，保留原始 stdout/stderr/exit、审计 SHA256、可复跑命令和 CI artifact。新增测试数不设虚构指标，所有测试必须真实执行。
7. 在独立新提交中交付 `development/a6/WORK_DELIVERY_ISSUE8_FOR_CHAT_AUDIT.md`，附分项 PASS/FAIL/BLOCKED/NOT_TESTED 和源提交SHA，移交 Chat 重新独立审计。不得声称正式发行通过。

### 门禁
保持 `PIT_VALID=0`、`REAL_ACCOUNT_VALIDATED=NO`、`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`。绝不访问真实交易API或执行交易。所有变动只限开发分支；PR #9 保持 DRAFT，禁止合并。

执行完成后返回 GitHub 提交 SHA、报告链接、实际测试结果及失败证据，不允许仅返回计划。
