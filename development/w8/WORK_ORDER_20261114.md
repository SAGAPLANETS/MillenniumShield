# 《千禧年之盾完整版》｜W8 Work 正式执行单（2026-11-14）

**执行主体：ChatGPT Work（必须真实执行；GitHub Issue本身不会自动启动Work）。**
**交接顺序：Work开发/独立运行测试→Chat审计真实输出→若FAIL，Chat下发具体修复→Work继续；若PASS，Chat批准下一步。**
**工作位置：私有仓库 SAGAPLANETS/MillenniumShield-Updates 的 dev/w8-gemini-redteam-20261114 分支。**
**生产版本冻结：main/releases/latest.json仍为20261113.3；本轮不修改它。**

## 0. 冻结状态及证据等级
- 2026-11-13用户Windows真实ETH/BTC 1H行情2/2 GET成功，各99条闭合K线；W8正式真实预报Vintage=0。
- 原 W8_DATA02离线测试曾为8/8 PASS；Chat曾报告另4项边界测试，但随后查到before/after混源，**这些测试必须由Work重新、亲自、隔离复跑，不接受转述**。
- 本开发分支已存在：`development/w8/candidate/roles.py`、`development/w8/tests/test_clock_axis.py`、`development/w8/tests/test_offline_five_horizon_ledger.py`、`development/w8/CHAT_INDEPENDENT_GEMINI_CODE_REVIEW_20261114.md`、`development/w8/WORK_EXECUTION_STATUS_20261114.md`。
- W8官方父代码在 `updates/v20261113.3/files/apps/w8/W8_DATA_02/roles.py`；SHA256 `9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b`。
- 当前候选的SHA256声称 `35f841bf64942974a4af8bbca21d0018b308619e7b12b63254bc33ec9fa531e1`；**Work应重新计算，按实际字节判定身份，不盲信声明**。
- W8真实完整源码及冻结父模块可能不全在GitHub更新仓库；需复用已保存的原始 ONECLICK/DATA01/DATA02/BRIDGE 资产。如Work空间不可访问，应先搜索同仓现有资产/连接文件；找不到就明确标注 MISSING_PARENT_SOURCE，不能捏造源码、测试结果或真实原始HTTP回执。

## 1. 本轮唯一目标
**真实执行并验收已有W8五期限发行全链路的离线可复现性，定点修复导致发行失败的已证明缺陷**，以便后续在合法可用的真实数据流中启动首份当时发行的W8预报。
本轮不新增W9/A7，不重写W7预测模型、P0/A6账本，不修改S1通知，不折腾ntfy，不要求用户下载或Windows操作。

## 2. Work必须实际操作
1. **源身份和环境**：分别恢复官方 `20261113.3` before 与开发candidate after；不同路径，不污染Python sys.path。先SHA256比对，冻结依赖不改。
2. **执行现有测试**：真正运行原 W8_DATA02测试、`test_clock_axis.py`、`test_offline_five_horizon_ledger.py`。这些是待验证候选，不预设PASS；如果当前脚本存在错误，修正脚本并在报告中记录原始失败、问题来源、补丁和复测结果。
3. **时钟负控**：`.123Z`与`.123000Z`同一UTC的对照、真实差1毫秒、ETH/BTC时轴相差1根hour bar、正常DATA01从同一原始receipt填充多个时间字段、不同来源的receipt字符串。只修复验证到的缺陷，不静默取交集、不放宽新鲜度、PIT、隔离和交易禁令。
4. **贯通全链路**：恢复 `capture(receipt)→DATA01.normalize→roles.build→bridge.prediction→make_forecast→W8VintageLedger`，验证1/3/6/12/24H五个期限均产生真实测试输出（可以ABSTAIN并标注原因）；保证合成身份不升级为真实前瞻、失败不生成伪账本。
5. **时窗语义**：检查target_for训练/预测一致性。现有target窗口从下一个整点起，即发报后最临近的部分小时不在1H标签内；以正确的面向用户标签/新需求报告说明，不要擅自修改冻结模型标签。
6. **自然评分与资格**：判断未来窗口end是否真的成熟，核查新鲜原始未来K线receipt、哈希和时间；`candidate_score()`若仍为`forward_score_admitted=False`，严禁称正式已验收真实评分。严禁把历史11/13数据在11/14回填成“事前发行”。
7. **性能**：报告五期限全链路真实本地运行耗时、CPU/内存和必要的有界优化。若耗时超过期限，记录真实运行与分析，不改动时钟/新鲜度合约来过关。

## 3. Work应交付
- 本分支上的最小源码patch及**新鲜实际运行**测试脚本；
- BEFORE/AFTER源哈希、diff、完整stdout/stderr、测试数量及逐项状态；
- 每期限输出对象、账本记录ID、读回一致性、ABSTAIN及原因；
- 运行环境及输入来源身份（synthetic / historical research / genuine forward）；真实原始回执不可用时明确写 `RAW_WINDOWS_CAPTURE_NOT_ACCESSIBLE`；
- 失败原因与仍阻断真正前瞻发行的条件；禁止隐藏FAIL；
- 单一审计报告 `development/w8/WORK_DELIVERY_FOR_CHAT_AUDIT.md`，写出上述全部证据与各文件确切位置。

## 4. 绝对禁止
不得提交/更新 `main`、`releases/latest.json`、已有冻结文件、Windows用户电脑；不得造假测试、真实行情、未来真值、批准或预测优势。
`PIT_VALID=0`, `REAL_ACCOUNT_VALIDATED=NO`, `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`, `FORMAL_TRADE_PERMISSION=DENY`, `AUTO_TRADE=PROHIBITED` 保持。
只有外部真实限制可真正视为限制；项目内部软件控制需要明确代码证据与可审计的合法执行路径。

## 5. Chat接收之后的处理
Chat独立恢复同一份提交字节和输入数据，在隔离环境复跑；测试失败或缺失真实证据即FAIL/CONDITIONAL，不许写“全部完成”。Work完成后在原会话返回**分支、提交 SHA、报告路径、实际 PASS/FAIL/BLOCKED**，供Chat独立审计。Chat未通过之前不制作正式发布。

**工作状态：工单已编写；尚待实际Work会话执行。**
