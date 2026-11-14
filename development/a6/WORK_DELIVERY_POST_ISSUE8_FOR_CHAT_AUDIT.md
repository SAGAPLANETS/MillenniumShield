# Issue #8 后续 · Work → Chat

开发分支 dev/a6-attribution-hardening-20261115；GitHub 基线 1aaa68643bfca049ef7998f598d16bb15d4df77b，按固定 blob 恢复相关文件。当前交付 SHA 由本报告的固定链接及 Work 回执提供。Work 私库完整 checkout 因无认证 BLOCKED，见 evidence/post_issue8/checkout.*，未宣称本机全仓 checkout。正式发行 HOLD。

| 范围 | 裁决 |
|---|---|
| A 口述分层 | PASS：SHORT_PREVIOUS 原 60→108 加入第五次 +12 到 120，约 0.140U。跌破下限后报告停止，原因、结局和是否平仓未知；SHORT_NEW 为独立 60U、1800–2030、25 格，假定等差 9.2，0.0931U 仅口述，实际数量、费率、杠杆、日配对均未知。两轮均 USER_REPORTED_UNVERIFIED。 |
| B 真实优化 | BLOCKED_MISSING_MARKET_OR_FILL_DATA；真实最优 NOT_IDENTIFIED，不输出真实日收益或预测日配对。 |
| B 条件模型 | PASS：六档条件敏感性、按 UTC 日汇总已完成配对、分开毛利/费/资金费/期末浮盈亏/净权益变化/不利敞口；合成排序先应用配对次数、最低单次净收益与风险上限，再最大化净日配对收益合计。合成赢家 27 只用于验证算法。 |
| C 本机实际执行 | PASS：新增 5/5、继承账本 10/10、验证 6/6、localhost 7/7；S1/W8/A6 联动另实跑，首页/API/CSS 200，子进程退出 0。 |
| C 完整 checkout GitHub CI | PASS：源码与本机证据提交 `019b291b4231d4be26c67ba3e35325852562c591`，GitHub [Run 43640699737](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43640699737)，Job 132587415447，Artifact 14130764895，完整 checkout、回放与上传成功。本证据回执提交不改运行源码。下载 ZIP 校验 SHA256 `1f2540433130679dcf12314c04c005b98e0a1e6c072a038ead5aecd36ed30248`；[原始 job 日志](evidence/post_issue8/github_job.log)。 |
| 真实账户、市场、清算、发布 | BLOCKED / NOT_TESTED。0 市场 GET、0 交易。 |

敏感性假设：卖价1915、等量、双边各0.02%，每单位净收益为 Δ−0.0002×(3830−Δ)，Δ=230/格数。若假设25格完成20次，25/27/28/30/33/35格严格超越需21/22/23/25/28/30次。若基准完成 N 次，阈值 floor(N×基准单次净收益/候选单次净收益)+1；比率见机器输出。未以两轮口述拟合费率、数量或收益。

本模块只消费逐日已完成配对与外部给定的浮盈亏/敞口合成字段；不从 K 线推出成交、不模拟真实排队、未验证在60U下可融资。配对取同日提供的已完成记录，SHORT 卖高买低；等差是候选参数，不要求模拟填价恰等于格距。盘口、逐笔、1分钟OHLC、订单历史、费用及批准保留接口但不接纳真实源。区间外成交拒绝；突破可停止新增订单，但不能推定自动平仓、爆仓、真实清算或最终收益。显示的风险上限单位与合成输入一致，未标定真实维持保证金。实际生产权限不变。

仓库根运行：`bash development/a6/replay_post_issue8.sh /new/evidence`。原始 stdout/stderr/exit、HTTP 请求响应、逐步 CSV、两类优化输出、S1 JSONL 和 SHA 清单在 [evidence/post_issue8](evidence/post_issue8)。工作流仅开发分支及指定 PR 范围；无发布步骤。禁止合并 PR #9。保持 PIT_VALID=0 / REAL_ACCOUNT_VALIDATED=NO / PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED，交 Chat 独立审计。
