# Architecture V1 未完成事项

| 项目 | 当前状态与缺口 |
| --- | --- |
| Step 11 Windows 原生启动器与守护进程 | 已新增本地候选。由 Windows 子系统守护通过命名管道调度工作进程，专用 SQLite 记录每步证据。原机验收待完成。 |
| Step 12 Windows 四合一指挥台 | `NOT_IMPLEMENTED`。待核对市场天气与日历、网格研究与五动作、风险与报警、系统状态与审计证据的原始合同，以及安装、升级、回滚、迁移和原机验收。 |
| Step 03 外部来源 | 固定归档缺少可准入宏观收据，默认可选来源门禁返回 `DEGRADED`。 |
| Step 04 市场状态 | 固定归档每轨 99 根，归档时点的结果为 `BLOCKED_BAR_GAP_DETECTED`，默认运行时点的结果为 `BLOCKED_BAR_TTL`。 |
| Step 05 与 Step 06 | 尚无独立验证的 PIT、校准及 W8 真实发行证明。真实预测 `ABSTAIN`，真实方向 `WAIT`。 |
| Step 07 至 Step 09 | 真实账户账本未获准入。现有生存边界、净权益和五动作在合成场景中执行。 |
| Step 10 与 S1 | 归档观测和合成演练可回放。持续监控、设备送达和 Windows 原生验收待验证。 |
| 既有 Windows 回归 | d7 本机基线有 SQLite 句柄清理、符号链接权限和迁移版本断言问题。故障注入测试使用独立的 Git 替身，生产洁净工作树预检和对应拒绝断言保留。 |
| 独立签收 | 当前改动位于 `redesign/architecture-v1` 工作树。独立代码审计、正式基线签收和 P1 候选审查仍待完成。 |

`AUTH_EXHAUSTED` · `NEW_GETS=0` · `PIT_VALID=0` ·
`STEP05_REAL_FORECAST=ABSTAIN` · `STEP06_REAL_ROUTE=WAIT` ·
`FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED` ·
`WINDOWS_NATIVE=NOT_RUN`。
