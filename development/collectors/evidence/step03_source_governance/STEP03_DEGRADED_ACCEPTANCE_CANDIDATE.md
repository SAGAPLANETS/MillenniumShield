# Step 03 阶段收口评估 · 候选标准，未验收

**结论：可以提议“有明确降级边界的工程验收”，但目前只能交审，不得自行将其记为通过或放行 Step 04。** 可选来源不可合法取得，本身不必阻断数据层工程收口；缺失是否真的能隔离、错误的时点或失联状态是否会流入决策，才是安全门槛。当前状态继续 HOLD_REAL_SOURCE。

| 层级 | 已有证据／处理 |
|---|---|
| 已验离线工程 | 冻结 v1–v4 迁移与原始收据存储、正文哈希、解析/入库事务回滚、定点 Decimal 与修订幂等、收据时点因果桥、三类数据的类型化读取；这些由既有审计支持，本轮没有重跑。见 [因果桥复审](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6897964447)、[十进制复审](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6900353510)。 |
| 已验真实单次来源 | Treasury 2026 XML，US2Y/US10Y 各 218；BLS CPI 日历 14 条；Fed FOMC 日历 16 条。三者旧额度已耗尽；单次收据不证明持续可用、官方首次发布或历史 PIT。见 [来源矩阵](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/90ae29ecb88e368501a3fe7d2d01ebcd9f7c4e88/development/collectors/evidence/step03_source_readiness/STEP03_SOURCE_READINESS_OFFLINE.md) 与 [日历独立复审](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6898809655)。 |
| 缺源可选项 | BLS NFP 日历：一次真实 403 后 `BLOCKED_REAL_SOURCE`，不得重试、换域或代理；不能推广为 BLS 全域禁止。BEA PCE 日历：`BLOCKED_POLICY_UNVERIFIED`，零请求。其他真实未验的宏观实际值、VIX/WTI 日值、DXY、QQQ/SOXX、黄金、共识/预期差、强平、ETF 流量、稳定币供给均可在明确禁用后保留 `UNAVAILABLE`；不能计为真实通过。扩展 OKX 属独立授权范围，不补齐为宏观源。 |
| 必须继续阻断的安全边界 | 任何依赖缺源的必需决策路径，必须拒绝输出或进入显式不可用；任何把缺失映射为零/中性、静默替代、回填穿越、把排期或 HTTP Date 当官方首发、将盘中日期标签当收盘形成时间、将失联旧收据无标签当当前有效值的路径，都不得上线。未经验证时只允许归档/诊断，相关值不得进入决策。授权与交易/PIT 门槛仍独立。 |

## 交 Chat 的候选验收条件

1. **冻结运行配置和依赖清单。** 逐项声明来源是必需、可选还是禁用，明确实际值与日历分离。缺失可选源不会偷偷触发网络调用、替代输入或改变特征语义；任何必需源不可用则拒绝依赖路径。仅允许已获准路径执行；旧单次额度耗尽，不推导持续采集许可。
2. **待另行授权后，用离线 fixtures 验证消费侧。** 至少覆盖 403/429、政策阻断、超时、解析失败、缺值、过期、BLIND、后续修订、未形成的同日收盘及未知发布时间。验证最终消费输出中的来源状态与不可用原因；对盘中同日 CLOSE 明确按经审定的形成时间约束筛选，或整类禁用。对失联旧值若允许用于诊断，必须带上失联/陈旧状态，且不进入把它当实时确认的决策路径。只有底层状态函数存在，不等于消费者已做到。本轮不实现、不执行这些新增验收。
3. **证据和状态隔离。** 提交固定代码/配置 SHA、离线输出和哈希、既有单次来源证据交叉引用、显式未验清单。未知首发保持 NULL，公开可读不等于授权，正式历史 PIT 保持 0；不得以缓存、模拟数据或代理值补出“真实通过”。
4. **独立复审。** 由 Chat 判断能否以受限工程范围验收，候选标记 `CANDIDATE_DEGRADED_ENGINEERING_ACCEPTANCE` 不表示已验收。若安全边界没有端到端证据，保持阻断，或进一步缩小受审路径。全量真实来源验收、PIT 认证、任何 Step 04 启动均另行决策。

本轮只新增分析、矩阵和未发送草稿；real_gets=0、未启动 CI、未申请账号密钥、未改生产代码/DDL、未合并 PR。STEP03_FULL_ACCEPTANCE=HOLD_REAL_SOURCE；STEP04=NOT_AUTHORIZED；PIT_VALID=0；FORMAL_TRADE_PERMISSION=DENY；AUTO_TRADE=PROHIBITED。
