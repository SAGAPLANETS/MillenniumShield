# W8 Issue #3 · Work → Chat 审计交接 · 2026-11-14

**WORK_SELF_TEST_ONLY。隔离入口及合成链路 PASS；真实行情、首次真实发行与自然到期评分 BLOCKED。** 在 `dev/w8-live-forward-20261114` 实施，基于包含已审计提交 `77f8e5bb24faa12d22b5b93576d6811e96ce1663` 的工单提交 `53c033e0bb23f28e95ab6c0028168a067c9ef22e`。本轮只新增 `development/w8` 研发文件；正式 20261113.3、更新清单及冻结父件均未改。

| 验收项 | 裁决 | 可复核证据 |
|---|---|---|
| 隔离启动、源及冻结身份 | PASS | [入口](live/run_candidate.py) 固定 ONECLICK 原 ZIP SHA；只在新运行目录覆盖 Issue #2 候选，核实实际加载路径和 SHA `c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd`，验证 Bridge、DATA-01 与 31 项冻结依赖。入口本身 SHA `f171e6c7610ca77cfc2137c202daf96cc9127881ce1467c0efe967aa4da8b5c1`。 |
| 合成全链路 | PASS，5/5 | 双资产各 99 根确认 K 线；原始回执及映射重验 → DATA-01 → Issue #2 roles → Bridge → 用独立的合成发行时间封存 → 冻结 SQLite 台账写入和关闭重开。全部方向 ABSTAIN。 |
| 针对性测试 | PASS，8/8 | [测试源码](tests/test_issue3_candidate.py)；收据哈希、未闭合、缺柱/错轴、未到达/过期、缺审阅、部分追加不发布、过期未到期评分门禁、隔离目录保护。评分时钟负控采用受控 stub，未产生真实评分。 |
| DATA-02 冻结回归 | PASS，8/8 | 原测试从候选隔离 runtime 执行；见 `roles_regression.*`。 |
| Work 公共数据读取 | BLOCKED，0 GET | [probe 报告](evidence/issue3/probe.report.json)。托管网络允许列表未包含 `www.okx.com`，`NO_EXTERNAL_ACCESS`；也未找到本次获准的独立执行端及适用批准证据（`MISSING_EXPLICIT_PERMISSION`）。未开 socket；HTTP 状态不存在，不能裁决 `PUBLIC_ENDPOINT_BLOCKED`。 |
| 原 Windows 入口 | BLOCKED | 调用冻结 `native_gate()` 得到 `WINDOWS_OWNED_EXECUTOR_REQUIRED_NO_CLOUD_CAPTURE`：Linux/Python 3.12.14，属 `NATIVE_PLATFORM_MISMATCH`，不代表外部法律限制或交易所故障。 |
| 首份真实发行、自然评分 | BLOCKED，0 / 0 | [真实入口无收据实跑](evidence/issue3/issue.report.json) 返回 `MISSING_ORIGINAL_RECEIPT`，无真实发行时间、目标、ID 或账本。该项与外部访问阻断分别记录。 |

真实逐期限裁决：1H、3H、6H、12H、24H 均为 `ABSTAIN`，实际 `vintage_id/issued_at/target/checkpoint=null`，无真实评分。真实 GET、导入、拟合或发行耗时没有测量。

**合成结果与性能。** [逐期限完整预测、目标、冻结模型身份与账本摘要](evidence/issue3/drill.report.json)，[独立 SQLite 只读核对](evidence/issue3/ledger_readback.stdout)。合成发行 2026-09-16T01:00:30.123Z；下一整点起算 02:00Z，发行后紧邻的部分小时不属于 1H 窗口。五条记录均为 `SYNTHETIC_REPLAY`，无评估记录。台账 SHA `c83e9409eff819179cb5f789cd6739964e098a71b0e439667d913f40a650c4bf`，checkpoint seq=5、head `45391d0376a3aa88d617cb344738b9b494fcbee15560640190d967b97c259d74`。实测墙钟 35.89s，导入及原始映射重验 0.100s，拟合 27.95s，发行及台账 7.62s；用户态 35.45s、内核态 0.39s、RSS 68,880 KiB。此耗时只适用于本次合成规模，不能外推真实 GET 或外部审阅能否在 600 秒内完成。保留 300 秒接收、600 秒锚点、60 秒本地发布约束。

**复现与失败记录。** [命令与输入合同](live/README.md)，[原始 stdout/stderr/exit 及哈希](evidence/issue3)。首次专项测试 7/8：测试在同一进程再加载另一 runtime，身份保护正确拒绝；改为 CLI 独立进程后 8/8。冻结回归首次误用 `-I` 导致测试脚本目录未加入路径，原样改以 `-E -B` 运行通过。合成负控只证明代码路径；真实入库与评分没有被提升为 PASS。

**合规接力。** 由负责数据准入的一方提供能访问固定 OKX 公共端点的获准采集服务及独立接纳回执。这个入口不做 GET，能接收获准服务交付的两份原始响应，不需要老师手工搬运。未批准时不改代理、域名或 Windows 门禁。原始收据超过时限或审阅赶不上窗口则弃权，不补发。真实发行成功后，用发布报告的 Vintage/target 绑定获取独立未来原始响应；到期前只返回 `NOT_MATURE`。之后候选评分始终 `forward_score_admitted=False`，不写正式评估台账。

`PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`
