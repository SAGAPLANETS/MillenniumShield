# Work正式研发任务书｜《千禧年之盾完整版》 Issue #5

正式工单：https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/5

## 必须遵循的前置验收
Issue #4 经Chat独立离线审计PASS，但W8真实行情、预测发行、自然评分仍为0。前置审计报告：`development/w8/CHAT_INDEPENDENT_AUDIT_ISSUE4_20261114.md`，请Work在本分支读取并核实。不能把可重复的模拟性能当成真实前瞻发行。正式20261113.3冻结。

# 《千禧年之盾完整版》｜Issue #5｜W6真正统一只读工作台（W8 + S1 + A6）

**前置裁决**：Issue #4 Work提交 `18092ceab0af3dc698818a92b8873d5b7f0dc351`，Chat独立审计`CHAT_INDEPENDENT_OFFLINE_PASS / REAL_FORWARD_ADMISSION_DENY`（[报告](https://github.com/SAGAPLANETS/MillenniumShield-Updates/blob/dev/w8-issue4-gates-20261114/development/w8/CHAT_INDEPENDENT_AUDIT_ISSUE4_20261114.md)）。W8离线五期限与4383×2性能已可重复；真实W8/评分仍0，外部独立授权和真实采集不具备。**不得借下一轮工作绕过W8信任根或重新假造市场数据。**

**本轮Work目标**：交付能实际启动、在浏览器使用的《千禧年之盾完整版》统一**只读**界面候选，不再只有离散离线日志。以W6现有冻结候选为起点，整合W8预测账本、S1监测状态/告警证据、A6网格生命周期风控证据及每项来源/时效等级；数据缺失时明确显示缺失，不填伪数。这轮不改交易算法，不接账户，不联网交易所，不发真实推送。

## 1. 工程分支与输入
- 从 `dev/w8-issue4-gates-20261114` 最近的Chat审计提交分支新建 `dev/w6-unified-readonly-20261114`；若已有独立W6开发分支，则隔离读取并注明来源，禁止对main、`releases/latest.json`、正式`20261113.3`写入。
- 来源包括仓内正式 `apps/w6/w6_status.py`、`AEGIS_A6_W6_FULL_CANDIDATE_20261114.zip`、S1本地包`AEGIS_S1_LOCAL_ONECLICK_20261113.zip`、Issue #4 W8候选及已有不可变台账接口；按真实可获得的源文件恢复、验证SHA。找不到的资产**清楚报MISSING_SOURCE**，不得从README猜代码或要求用户搬运ZIP。
- 只读本机服务优先绑定 `127.0.0.1`、无公网默认监听、无自动交易入口、不接OKX API密钥，独立创建输出目录。

## 2. 必须实现（代码，不能只出Figma/计划）
1. **统一首页**：S1 BTC/ETH 1m监测状态（当前是否真正运行、最新采样UTC、Trade/Mark、盲态、告警阈值、最近告警、通知是否被外部确认送达）、W8五期限（版本/真实vs合成/发行时间/目标窗口/ABSTAIN/训练与校准资格/账本checkpoint）、A6多空网格风险（五动作`CONTINUE/STOP_ADD/REDUCE/EXIT_NOW/EXIT_REARM`，仅展示合格输入的可验证建议，不作操作按钮）分区。
2. **证据适配器**：读取已有真实/测试产物的指定只读路径，以哈希、schema、版本、来源类型、发报时间、数据时效为基础分类。必须辨别`REAL_FORWARD`、`SYNTHETIC_REPLAY`、`RESEARCH_IMPORT_UNVERIFIED`、`NO_DATA`、`BLOCKED`；非法/过期/伪造文件不得被提升为“实时”“可交易”或可靠方向预测。模型标`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`时不呈现确定性概率结论。
3. **全生命周期风控视图**：基于冻结A6结果只读渲染仓位、权益、保证金缓冲、方向、潜在强平压力、规则五动作、风险说明与最后采样时刻。没有`REAL_ACCOUNT_VALIDATED`时显示`ACCOUNT_NOT_VALIDATED`，不得编造账户敞口或算法结论。
4. **具体错误和恢复信息**：缺外部信任根`DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT`、W8真实Vintage=0、S1真实通知未验收、数据迟到/冻结不一致等应给出机器可读状态及页面可见说明；禁止绿灯代替未知。
5. **Windows最终安装方向**：本轮不需要Windows开发或用户测试，但给出独立入口、依赖、路径/端口、失败关闭和未来部署适配路线；不破坏现有Windows原生观测器条件。

## 3. Work必须实跑并交付
- 启动候选本机只读服务，**真实HTTP localhost** 获取页面与状态API，并保留完整请求/响应、退出状态、网络绑定地址、截图/结构化DOM断言（条件允许时）。
- 至少覆盖：全无真实数据；仅有带标记的W8合成账本；有效合成S1告警但无真实送达；A6历史/模拟结果；错误哈希、未来时间、过期采样、篡改台账、输入路径错误、HTML/脚本注入、非本机监听拒绝、GET以外的交易变更请求拒绝。证明每个场景不会伪造实时状态或执行交易。
- 继承对现有W6/S1/A6相关的必要回归；不得更改冻结算法来让界面用例通过。
- 提交**真正可用**的启动器、read-only API、页面资源、fixture、测试、执行日志和SHA清单；入口和主要数据解释必须中文。
- 交付 `development/w6/WORK_DELIVERY_ISSUE5_FOR_CHAT_AUDIT.md`：实际提交SHA、启动命令、工作截图或HTTP文本、逐项测试PASS/FAIL/未测、源身份、演示数据警示、下一阻断；不进行正式发布。

## 不可越界
`PIT_VALID=0`, `REAL_ACCOUNT_VALIDATED=NO`, `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`, `FORMAL_TRADE_PERMISSION=DENY`, `AUTO_TRADE=PROHIBITED`不改。S1真实持续轮询/外部手机送达、W8真实GET/前瞻、A6真实账户和全球宏观长期模型**尚未获证实**，页面必须据实展示而非伪造成已完成。源敏感信息不在界面回显。

**交接顺序**：Work实际实现与自测→返回GitHub提交SHA及报告→Chat独立源码/HTTP/边界复审→下一轮定点修复或推进S1持续运行。请勿再只提交一份计划，不要求用户手动下载或跑Windows。

---
**回交对象**：`development/w6/WORK_DELIVERY_ISSUE5_FOR_CHAT_AUDIT.md` + 完整源码差异、实际localhost HTTP日志、测试、提交SHA。由Chat独立复审。**创建工单不等于Work自动运行**。
