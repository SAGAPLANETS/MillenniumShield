# 《千禧年之盾完整版》｜Issue #2 Chat 独立审计（2026-11-14）

**审计提交**：`77f8e5bb24faa12d22b5b93576d6811e96ce1663`。Work报告：`development/w8/WORK_DELIVERY_FOR_CHAT_AUDIT.md`（固定该提交读取）。

**裁决：`CHAT_INDEPENDENT_OFFLINE_PASS`，仅限 W8 定点时钟修复、离线合成发行及合成后验候选评分合同。真实前瞻 `BLOCKED`，真实自然评分 `BLOCKED`，模型可靠性/真实交易 `NOT_APPROVED`。正式主分支不更新。**

## 独立源码与冻结依赖恢复
- Chat 本地具备四份原始ZIP；逐一检验压缩完整性 PASS。SHA256：
  - ONECLICK `bb600ab33cb394f853b2c584e6b4fc120cd2e45d61a0aad525fc22bdfa4fb5b7`
  - W8 BRIDGE `952ee6dfe89372eeb7cd28332bf509d3c16ea2c8df3bd5882d621b26ea448215`
  - DATA-01 `c7b8880ed8156865233f02199e5a7596f9d11d8661c3dd38679d90b511bf51b4`
  - DATA-02 `d20140945881ee1c27d6c0a7b80c3a0c39ada49d14b5eb4caeb4da761318a1e1`
- 分离 `official` 和 `candidate` 两份目录运行，不污染父件。正式 .3 `roles.py` SHA256 `9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b`；从官方 .3/先前dev候选重建本次 Work 候选，其SHA256 **精确等于** `c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd`。
- 逐字节检查原ONECLICK 60个文件；除了候选 `W8_DATA_02/roles.py` 外全部与原 ZIP 一致；`x.verify_frozen()==31`。检查 GitHub `288f360... → 77f8e5b...` 比较：81个文件改动全部在 `development/w8/`，main `releases/latest.json` 读取仍为 `20261113.3`。未检出正式发行变更。

## 独立执行结果（不是采信 Work 自测）
1. Chat 自写8项边界/负控：候选 **8/8 PASS（0.757s）**；正式 .3 相同8项 **6/8，其两项同义UTC拼写失败**，分别返回 `LIVE_RECEIPT_REQUIRED` 和 `CROSS_ASSET_AXIS_MISMATCH`。覆盖：毫秒截止两种ISO、独立ETH/BTC收据、事件时间拼写、差1ms、缺资产bar、301秒迟到、601秒过期、冻结身份。
2. 继承 `W8_DATA_02/test_roles.py`：正式 .3 **8/8 PASS（25.499s）**；候选 **8/8 PASS（25.322s）**。
3. 继承 `W8_DATA_01/test_w8_data01.py`：**11/11 PASS（2.284s）**。从SHA匹配的W8 BRIDGE原ZIP恢复原 ONECLICK 未包括的 `demo` 合成示例后运行，未改冻结代码。
4. 继承 `W8_BRIDGE_01_RELEASE/candidate/test_w8_bridge.py`：**19/19 PASS（56.301s）**。独立在原始冻结 Bridge 源上执行。
5. Chat 自写独立合成原始字节→receipt/MANIFEST→`DATA01.import_capture`→`verify_imported_source`→`roles.build`→五期限 `make_forecast`→不可变SQLite Ledger追加/重复幂等/关闭重开读回/篡改拒绝→`DATA01.candidate_score`：**5/5合成发行 PASS；5/5合成评分 PASS**。候选身份匹配，冻结31项匹配。拟合20.373s、全链路27.878s（本审计环境，与Work硬件不同，不能拿此测Windows SLA）。
6. 五期限 `1/3/6/12/24H` 全部 `UNCALIBRATED_FORWARD_RESEARCH_ESTIMATE`，方向 `ABSTAIN`，模拟评分 `SYNTHETIC_SCORE_ONLY`、`forward_score_admitted=False`、`W5B_REAL_SCORE_APPEND=False`。到期前1ms的候选评分拒绝；原始收据不同于已发行输入；测试账本5条，重复追加不增记录，篡改拒绝。
7. 独立复核 Work 在仓证据 `evidence/work_20261114/fixed.clock.stderr`（6/6）、`raw.fixed.stdout`（五期限及拒绝记录）、`raw_summary.json`（身份、事件数、目标）和退出码。初次失败日志如实保存。提交暂无GitHub状态检查，因此不能把本地日志当自动CI。

## 发现与限制
- 新修复保留原始行record_sha校验；通过解析UTC时刻比较合法等价拼写，不为真正不同的1ms或小时轴错位开绿灯。为调用冻结`visible_source`，候选在**临时单行视图**里对齐两收据字段的文字表示，再通过原冻结可见性门禁。确认原始数据和来源哈希未在持久数据集中修改，测试足以支持本轮特定离线范围，不等于证明任意攻击模型安全。
- 目标定义是“**下一整点开始的未来N小时**”；从发行到下一整点之间的空档不在1H预测中。面向用户必须清楚标示，不能叫“立即未来1小时”。
- 模型尚无真实前瞻校准验证，不提供`LONG/SHORT`交易指令或可靠方向概率。即使候选估计里带有数值，`direction=ABSTAIN`、`PREDICTIVE_VALIDITY=INSUFFICIENT_EVIDENCE` 不变。
- Chat未获得2026-11-13 Windows原始HTTP回执，也没有真实新鲜行情采集。本轮 `REAL_FORWARD_VINTAGE=0`、`REAL_SCORE=0`，不能将9月合成发行当作真正的11月历史预报或真实未来评分。
- 开发candidate尚未纳入正式一键运行器/正式update入口；下一阶段需在隔离候选运行器显式加载此SHA并做受控真实读取/前瞻发行，不得直接覆盖main或以“已通过离线测试”冒充部署。

## 许可下一步
**批准前进到下一张Work工单**：候选运行器打包与真实前瞻受控发行。先证明合法外部实际访问可行与源身份，再取得真正新鲜ETH/BTC闭合1H双资产原始响应、发行时刻账本及到期评分观察，若外部环境客观不可达，给出可复核的限制证据、明确阻断类别及不需用户Windows操作的工程替代路径。不得修改冻结父件、绕过合法外部保护或虚构公共行情。正式版本仍 HOLD。

`PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `AUTO_TRADE=PROHIBITED` · `FORMAL_TRADE_PERMISSION=DENY` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`。
