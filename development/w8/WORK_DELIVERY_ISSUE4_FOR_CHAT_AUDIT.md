# W8 Issue #4 · Work → Chat 独立审计 · 2026-11-14

**离线工程 PASS；真实发行准入 DENY，真实采集和到期评分 BLOCKED。** 工作分支 `dev/w8-issue4-gates-20261114`，承接工单及独立审计提交 `ef932019c86ba96894571936024ab3aa69b89ef2`。正式发行保持 20261113.3。

| 项目 | 结果 | 实测证据 |
|---|---|---|
| P0-A 旧信任缺口 | FAIL，已复现 | [旧入口](evidence/issue4/before.stdout)接受自报审批编号和自算 SHA；仅复现审阅层，不是一次真实发行。 |
| P0-A 修订入口 | 离线 PASS；真实 DENY | [7 项专项](evidence/issue4/gates.stderr)：固定 Ed25519 公钥及预签名合成正控，错误签名、scope 更换、同登记域重放、原始 body 修改均拒绝；用真实 CLI 分别验证伪造编号和通过测试签名的夹具均不能发行。 |
| P0-B 完整规模 | 模拟性能 PASS；真实 SLA 未测 | [修订前](evidence/issue4/benchmark_before.json)、[修订后](evidence/issue4/benchmark_after.json)、[逐期限哈希对比](evidence/issue4/benchmark_comparison.json)。 |
| P0-C 核查及契约 | 证据分类 PASS；实际访问 BLOCKED | [受管能力与 Actions 查询](evidence/issue4/capabilities.json)、[probe](evidence/issue4/probe.json)、[隔离 collector 验证](evidence/issue4/collector.json)。 |
| 继承回归 | PASS | 原 Issue #3 **8/8**（原入口和修订入口分别运行）；冻结 DATA-02 **8/8**；Issue #2 时钟边界 **6/6**；冻结输入及依赖 **31/31**。 |
| 真实 GET / 前瞻发行 / 到期评分 | BLOCKED | **0 / 0 / 0**。1/3/6/12/24H 均无真实 Vintage ID、目标或账本检查点。 |

修订后隔离入口另实跑五期限合成发行 5/5，账本回读 5 条，墙钟 34.56s，台账 SHA256 `c83e9409eff819179cb5f789cd6739964e098a71b0e439667d913f40a650c4bf`（[离线演练](evidence/issue4/drill.json)）。

## 信任根与证据

真实审阅的唯一入口在未配置外部信任根时固定返回 `DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT`。不接受 CLI、环境变量、行情文件或本地 SHA 安装根；真实 issue 和成熟真实 score 共用此门禁。合成签名验证不被真实调用路径使用。预签名的夹具覆盖 purpose、scope、nonce、START、MANIFEST、两份 receipt 和原始 body；测试私钥未入仓。重放测试只覆盖同测试登记域。真实签名主体、受控注册、撤销与持久一次性票据尚未获准部署；详情见[信任与采集契约](live/ISSUE4_TRUST_AND_COLLECTOR.md)。

入口 SHA256：前 `f171e6c7610ca77cfc2137c202daf96cc9127881ce1467c0efe967aa4da8b5c1`；后 `ee995d91f6bf178132860578a6f1257575b85dff59d5bc24623978f3b8b450b6`。[补丁](evidence/issue4/entry.patch)。冻结 roles SHA256 `c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd`。各冻结依赖哈希均列在 benchmark JSON 的 identity 字段。

## 完整历史规模与时限

Linux / CPython 3.12.14；使用冻结 `x.b.data()[:2]` 的 ETH/BTC 各 **4,383** 根。两个资产各拼接 99 根独立构造的已闭合当前数据，标记 `SIMULATED_NEW_CLOCK_NOT_MARKET_DATA`。历史与当前之间没有补柱；历史档案保留原有观察时钟，不能当作 PIT。只调用 roles.build、五期限 prediction 和 finalize_issue_clock；这个基准不创建账本，模拟时钟不是实推时间。

| 指标 | 修订前 | 修订后 |
|---|---:|---:|
| 拟合墙钟 | 60.19s | 60.78s |
| 五期限预测与最终时钟校验合计 | 1.17s | 1.18s |
| 两阶段合计 | 61.36s | 61.96s |
| 模拟锚点预算剩余（初始已过 20s） | 518.64s | 518.04s |
| 峰值 RSS | 94,196 KiB | 94,108 KiB |

修订后用户态 CPU 62.77s、内核态 0.35s，含初始化。1/3/6/12/24H 成熟训练标签数分别是 **4309 / 1436 / 718 / 359 / 179**；五期限 bundle、prediction、训练 ID、状态、证据哈希逐项一致。没有改算法、样本、缓存、300s 收据限制、600s 锚点限制、60s 发行约束或冻结台账。此基准的 1.18 秒不包括真实 GET、独立签审或正式 ledger 提交；不宣称真实 SLA 达成。

## 网络分类及接力

执行端启动策略标签实读为 restricted，但这不证明特定域名不可达。对仓库当前基线查询 GitHub Actions workflow runs 返回空；这不证明整个仓库关闭 Actions，也不提供采集许可。未发现本次独立执行端、操作许可或真实审阅信任根。故 `NETWORK_ACCESS_UNVERIFIED / NO_PROBE_PERFORMED`，collector `UNVERIFIED_OR_NOT_AUTHORIZED`，实际 HTTP/TLS 错误为空，不能标为 `PUBLIC_ENDPOINT_BLOCKED`。冻结 Windows 原生门禁独立拒绝当前 Linux。可运行的隔离契约发出两端点限制计划并实测同一 DATA-01 合成导入，各 99 根；不派发请求。下一步由获准执行服务和独立授权方对接，保留原始网络与签审凭据，再交 Chat 验证，老师无需手工搬运。

## 复现与保留失败

[命令、运行器与契约](live/ISSUE4_TRUST_AND_COLLECTOR.md)；[原始 stdout/stderr、退出码及 SUMS](evidence/issue4)。保留中间失败：旧 Issue #3 专项最初期望旧错误标签；修订后保留旧分类并追加具体 DENY 原因。原版测试首次用符号链接布置夹具被原有文件保护拒绝；改普通复制后通过。网络 probe 的退出码 2 是预期阻断。不得把基准样本、签名夹具或离线估计升级为真实发行证据。

`WORK_SELF_TEST_ONLY` · `PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`
