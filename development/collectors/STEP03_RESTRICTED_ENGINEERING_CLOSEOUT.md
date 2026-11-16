# Step 03 受限工程收口与状态契约

归档基于 [Chat 审计 6914954942](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6914954942)，不产生新验收结论。固定消费门实施 `6f20bbd2233536887b96395e877980fdac11203d`，原始证据 `6952b505e05e09cd322f4300cf819b6b584c4c3b`。冻结解析器 `90ae29ecb88e368501a3fe7d2d01ebcd9f7c4e88`；来源治理 `0ff4e58c28b8b5aa9fba710d8079e1f25bf72733`。本次仅新增本页，不运行 CI、测试或来源请求。表内运行号全部指历史证据。

## 工程验收总表

| 范围 | 裁决及边界 | 实施 / 证据 SHA | CI Run / Job / Artifact |
| --- | --- | --- | --- |
| Step 01b SQLite WAL | `PASS_OFFLINE_STEP01B_WITH_TRACKED_LIMITATIONS`；11 项，含并发快照、checkpoint、事务回滚；Windows 未验 | `e7a2dfe36a94b40ff9a4f7df2e79f98042894b72` / `1f7ac39e9fb36faafd410fc038c6eadd120d30d3` | [43657057150](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43657057150) / [132637804148](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43657057150/job/132637804148) / [14137972635](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43657057150/artifacts/14137972635) |
| Step 02 加密采集 | 离线 9 项；原始离线裁决 `PASS_OFFLINE_STEP02_BLOCKED_REAL_SOURCE`，后续真实单次验收见下表 | `c5a30176ea2d5ea3c9fdc34183e6873f474f0436` / `3be4964694c35dcca0728067086336b34f51335d` | [43658827018](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43658827018) / [132643331324](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43658827018/job/132643331324) / [14138593443](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43658827018/artifacts/14138593443) |
| Step 03 核心 | `PASS_OFFLINE_STEP03_CORE_WITH_BLOCKERS`；宏观 10 项，SQLite v3，真实宏观来源与策略未验 | `a8a08b7f877176a3e8c990f8cd0b70baa9bfa1e1` / `22e680839c12e228ff2a0a875b8d6e0be6f27058`；[Chat 审计 6893181579](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6893181579) | [43664006137](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43664006137) / [132659275988](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43664006137/job/132659275988) / [14140949553](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43664006137/artifacts/14140949553) |
| v4 补充、预热与迁移 | `PASS_OFFLINE_STEP03_REMEDIATION_WITH_CAUSAL_GAP`；11 项；历史因果缺口由下一行修复，原裁决保留 | `2958a03f52a2fae923bced6879974d1295efda7a` / `dff44ea930fd98aac0f23807451ab1702b69f246`；[Chat 审计 6893768817](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6893768817) | [43706479244](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244) / [132788559815](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244/job/132788559815) / [14158980273](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43706479244/artifacts/14158980273) |
| 直接收据及类型化读取 | `PASS_OFFLINE_STEP03_CAUSAL_REMEDIATION`；7 项；接收前不可见，历史导入按收到时点研究，官方发布时间未知保留 NULL | `fb29e05aca31218669d9baf36fd89ae3d96d95ee` / `1776906cb0e2aa226278690828667fd6966a7126` | [43721965818](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43721965818) / [132835708328](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43721965818/job/132835708328) / [14164957269](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43721965818/artifacts/14164957269) |
| 十进制入库 | `PASS_STEP03_DECIMAL_REMEDIATION_OFFLINE`；6 项，保留数值精度与幂等，不静默截断 | `90ae29ecb88e368501a3fe7d2d01ebcd9f7c4e88` / `9bbeabe83f4dfd780693b2704a6e1e2b88d05c84`；[Chat 审计 6900353510](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6900353510) | [43752880618](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43752880618) / [132930512555](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43752880618/job/132930512555) / [14176794025](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43752880618/artifacts/14176794025) |
| 只读降级消费门 | `PASS_STEP03_DEGRADED_CONSUMER_GATE_OFFLINE`；10 项；SQLite 接口为测试终点 | `6f20bbd2233536887b96395e877980fdac11203d` / `6952b505e05e09cd322f4300cf819b6b584c4c3b`；[Chat 审计 6914954942](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6914954942) | [43855734882](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882) / [133259390799](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882/job/133259390799) / [14220402885](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882/artifacts/14220402885) |
| 最终继承回归 | 因果 7、补充 11、十进制 6、宏观 frozen/current 10/9、加密 frozen/current 9/8、总线 11、A6 21、W6 localhost 7；S1/W8/A6 共存回放退出 0 | 同消费门实施与证据 SHA；冻结差异为空 | [43855734882](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882) / [133259390799](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882/job/133259390799) / [14220402885](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43855734882/artifacts/14220402885) |

[原始日志、退出码及清单](https://github.com/SAGAPLANETS/MillenniumShield-Updates/tree/6952b505e05e09cd322f4300cf819b6b584c4c3b/development/collectors/evidence/step03_consumer_gate)。最终 Artifact ZIP SHA256：`88fa555664fcf4d4ca02e4fed4f3de7377241ea1784c6526531f22ca3575cd1b`。独审核对 138/138 项哈希，19 个正常退出码均为 0；`decimal_before.exit=1` 是保留的预期旧缺陷反例。SQLite v4 完整性为 ok、外键无错。消费门样本为 `SYNTHETIC_FIXTURE`；即使夹具的收据形状使用 `REAL_OBSERVED_UNVERIFIED`，也不是新真实采集。

## 单次真实来源证据与持续授权

| 来源 | 已有独立证据 | 持续权限或缺口 |
| --- | --- | --- |
| Step 02 OKX ETH/BTC | `PASS_STEP02_REAL_SOURCE_SMOKE`；20 条真实公开收据、238 条衍生记录、SQLite 检查通过；[43661835045](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43661835045) / [14140611257](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43661835045/artifacts/14140611257) | 单次补验独立范围，不扩展为历史补采或持续访问；不是 Step 03 宏观证据 |
| Treasury 2Y/10Y | 1 GET，HTTP 200；436 行、每系列 218，数据库及原始哈希独审通过；早期 harness 判定为假阴性，原退出记录保留。[Chat 审计 6898042106](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6898042106)；[43738404480](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43738404480) / [132886009290](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43738404480/job/132886009290) / [14171530966](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43738404480/artifacts/14171530966) | 单次额度已用；同日形成时钟未证实时消费拒绝；发布时钟未证实 |
| BLS CPI、Fed FOMC 日历 | 各 1 GET；历史验收分别有 14/16 条排期。[43739103151](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43739103151) / [132888105861](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43739103151/job/132888105861) / [14171507112](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43739103151/artifacts/14171507112) | 两个单次额度已用；排期不证明实际值或官方首次发布时间 |
| BLS NFP 日历 | 1 GET 返回 403，`BLOCKED_REAL_SOURCE`；[Chat 审计 6901758397](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6901758397)；[43759449490](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43759449490) / [132950730251](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43759449490/job/132950730251) / [14179522807](https://github.com/SAGAPLANETS/MillenniumShield-Updates/actions/runs/43759449490/artifacts/14179522807) | 阻断处理通过；来源未通过，不得重试 |
| BEA PCE 日历 | Batch A1 未尝试；独立授权后的政策预检亦停止在请求前，0 GET，`BLOCKED_POLICY_UNVERIFIED`；证据 `4991c58dcc61b49f690cfb20f9c410498394efde`，[Chat 审计 6902212587](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6902212587) | HTML 自动化访问条件未证实；公开内容使用及统计 API 条款不能代替 HTML 日历访问许可 |
| 其余 Step 03 来源 | 有离线合同、解析或读取覆盖的范围见下表；不存在该范围内的新真实来源验证。[Chat 审计 6914647806](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6914647806) | 未获得持续运行许可，缺证据时保持禁用或不可用 |

## 冻结来源依赖矩阵

以[实施内置 DEFAULT_MODES 与来源目录](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/6f20bbd2233536887b96395e877980fdac11203d/development/collectors/step03_consumer_gate.py)及[审计配置快照](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/6952b505e05e09cd322f4300cf819b6b584c4c3b/development/collectors/evidence/step03_consumer_gate/source_config.json)为准。快照不由运行时自动加载；调用者显式提供依赖模式和经独立审核的原始收据哈希。以下共有 22 项，默认 4 项 OPTIONAL、18 项 DISABLED，**默认无 REQUIRED**。分组行每个键状态相同。

| 登记键 | 默认 | 数据类型与限制 |
| --- | --- | --- |
| `treasury:US2Y`, `treasury:US10Y` | OPTIONAL | 收益率（百分比）；同日形成状态不明时拒绝 |
| `cpi_calendar:CPI`, `fomc_calendar:FOMC` | OPTIONAL | 仅排期 `SCHEDULE`；不产出公布值 |
| `vix:VIX`, `wti:WTI` | DISABLED | 有离线解析/因果合同；VIX 指数点、WTI USD/桶；`CLOSE_FORMATION_UNVERIFIED`，日标签不是实际收盘时钟 |
| `nfp_calendar:NFP` | DISABLED | 离线排期解析；403，`BLOCKED_REAL_SOURCE` |
| `pce_calendar:PCE` | DISABLED | 离线排期解析；`BLOCKED_POLICY_UNVERIFIED` |
| `fomc_actual:FOMC`, `cpi_actual:CPI`, `nfp_actual:NFP`, `pce_actual:PCE` | DISABLED | `ACTUAL` 独立；离线数值合同不构成真实来源授权或通过 |
| `DXY`, `QQQ`, `SOXX`, `GOLD` | DISABLED | 来源、许可或采集接口资格未验，不采用其他价格替代 |
| `CONSENSUS`, `SURPRISE` | DISABLED | 无合格预期或历史误差证据，不填零 |
| `LIQUIDATION_SUMMARY`, `ETF_NET_FLOW`, `STABLECOIN_SUPPLY_CHANGE` | DISABLED | 有离线结构与只读接口；不能声称有完整真实数据，部分场所强平不能当全市场 |
| `OKX_EXTENDED_HISTORY` | DISABLED | 扩展历史来源未验收，Step 02 单次烟测不覆盖 |

`REQUIRED` 不合格：完整依赖路径阻断，`features=null`，诊断数值全部置 null。`OPTIONAL` 不合格：`DEGRADED`，报告原因且只返回符合要求的其余字段；不填零、中性值或替代来源。`DISABLED` 不读值、不采集；未知配置拒绝。市场休市与来源失联是独立状态。新失败、未审核新收据或仅有 raw 而无匹配派生行时，不回退旧值。该保守去重边界可能减少可用性，不改写已有结论。数据事件、系统接收与官方首次发布时间分开；官方时间未知仍为 NULL，日历排期不是实际值。历史导入、模拟和后续修订不得变成旧决策时可知的信息。

## 正式放行仍缺的证据

- 每个要启用的真实来源需单独确认访问政策、执行域、端点、额度、有效期与持续运行批准，随后留存实际采集、时间、响应、入库和恢复证据。消费门 `AVAILABLE` 或 `DIRECT_RECEIPT` 不授予网络权限。
- 对实际启用的日终序列，先证明形成时间；需要官方首次发布时间或历史 PIT 时，须有独立证据。收据哈希 pins 需独立治理。未证实来源继续禁用，不补值。
- 正式策略消费者未实现或未在本范围验收；需另行授权再验证真实接入、必需依赖阻断、可选降级、失联恢复及策略端到端行为。Windows 原生和系统持续运行性能未验。Step 04 须由 Chat 另行明确放行。
- 市场数据通过不能替代预测验证、账户对账、实盘决策验收或交易授权。无新增冲突裁决；早期 Treasury harness 异常、NFP 拒绝、BEA 未请求及 v4 早期因果缺口按既有独审原样保留。

```text
PASS_STEP03_DEGRADED_CONSUMER_GATE_OFFLINE
STEP03_FULL_ACCEPTANCE=HOLD_REAL_SOURCE
STEP04=NOT_AUTHORIZED
PIT_VALID=0
REAL_ACCOUNT_VALIDATED=NO
PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE
FORMAL_TRADE_PERMISSION=DENY
AUTO_TRADE=PROHIBITED
```

本页提交 SHA 为归档定位；原实施、证据、CI 和 Artifact 标识不变。交 Chat 最终核验后另行裁决，Work 在此停止。
