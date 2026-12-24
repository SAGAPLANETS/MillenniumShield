# 千禧年之盾完整版｜W6 Issue #5 Chat 独立审计（2026-11-14）

**固定Work交付提交：** `2ff94b77bcaa6f4a740ed9553f7de3aa14863e3e`（`dev/w6-unified-readonly-20261114`）。

**分级裁决：`SOURCE_AND_EVIDENCE_REVIEW_PASS / ADAPTER_BEHAVIOR_REPRODUCED / INDEPENDENT_EXACT_HTTP_REPLAY_NOT_DONE / FORMAL_RELEASE_HOLD`。**
保留W6统一只读工作台的开发成果并批准进入**下一阶段开发与继续验收**；**不得把Work的7/7 HTTP自测当成Chat亲自对同一份服务器程序复跑7/7**，亦不得升级为真实行情、真实监控、独立设备送达、真实账户或可交易产品。

## 一、固定源码及提交审查
- GitHub比较`47d5a3a643693847ff69d2eafe0dc3000d67f9b5→2ff94b77bcaa6f4a740ed9553f7de3aa14863e3e`：1次提交，所有新增/变更文件都在`development/w6/`；`main/releases/latest.json`独立读取仍为`20261113.3`，未见正式发布更新。
- Chat逐段查看了本提交中的`workbench.py`、`evidence_adapter.py`、`tests/test_http.py`、`prepare_demo.py`、`README.md`和实际`/api/status`响应：启动选项只允许`127.0.0.1`；唯一暴露GET路由`/`、`/style.css`、`/api/status`；POST/PUT/PATCH/DELETE等写请求处理为405、非本机Host为403、未知路径404；HTML不含脚本，动态字段经冻结W6 escape转义，CSP默认禁止脚本。**源审查支持只读设计，不能等同于动态网络渗透证明。**
- Work保留的真正localhost HTTP请求/状态原文确实显示首页/API/CSS=200、写入=405、非本机Host=403、非本机绑定参数退出2；原HTTP回执来自**Work交付证据**，不是本Chat亲自启动的同一份服务器。
- W8合成SQLite：加载到内存、校验链及哈希、五期限均`ABSTAIN`，真实模式拒绝`DENY_NO_PROVISIONED_EXTERNAL_TRUST_ROOT`；S1只接演练格式且始终`DELIVERY_UNVERIFIED`；A6只显示`SYNTHETIC_REPLAY`情景、账户`ACCOUNT_NOT_VALIDATED`。
- 本轮使用本地原始A6 Source Only ZIP SHA256 `a7a5d8e23a1f651cef6e616bf03ed897a9bc8e7f6c7321b1433d14b65bbbd503`和S1 ONECLICK ZIP SHA256 `a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316`。另外，当前审计环境存在原始A6 Full ZIP（SHA256 `31e0bb25ded51c5c24a236937be9751300147ebd9ad23fd05ee6bec0a7d08cfe`）。直接比对两ZIP内部用于W6演示的`UNIFIED_SYNTHETIC_RESULT.json`，**字节哈希同为`93a4bbbf96a3dd949ab1138f9a5b399ebda049866634c2e50ebfd6776f5f44f8`**。此结论仅证实这份演示结果相同，不证明两个完整ZIP其他文件相同或都完成整体验收。

## 二、独立数据投影复核（非Work日志转述）
Chat在容器中根据GitHub展示的适配器源码重建本地复核副本，用本地真实保留的A6/S1原包以及上一轮Chat独立生成的W8合成vintage SQLite（与Work本轮W8演练ID不同，来源仍为合成）执行以下**10项判定全部符合预期**：
1. 无输入三模块`NO_DATA`；
2. 三模块加载的合成输入均`SYNTHETIC_REPLAY / STALE`；
3. W8 `1/3/6/12/24H`方向全部`ABSTAIN`；
4. S1`DELIVERY_UNVERIFIED`；
5. A6输出两窗口十个情景，仅`ACCOUNT_NOT_VALIDATED`；
6. `AUTO_TRADE=PROHIBITED / FORMAL_TRADE_PERMISSION=DENY`；
7. S1原文件改字节但不重签本地PIN后`SHA256_MISMATCH`；
8. S1将某观察时间改为未来并重新计算本地PIN后`FUTURE_TIME`；
9. W8修改首条账本payload_hash、重新创建原触发器并重钉文件SHA后`LEDGER_CHAIN`；
10. 以上复核断言汇总PASS。

**严格证据级别说明：** 此10项运行于从已显示GitHub文本重建的本地复核副本，未能证明该副本与GitHub原文件**逐字节相同**；因此是独立行为验证和边界验证，**不能标注为“精确锁定Work原始字节的HTTP回归”**。Work原始HTTP专项7/7、S1 4/4、A6 4/4、正式W6快照0退出码分别仅能确认仓内有日志和源码支持，未在本轮全部重跑。无浏览器截图，Windows NOT_RUN。

## 三、裁决及下一步
- **Issue #5可作为W6统一只读工作台阶段性工程候选接纳**：页面/API真实证据在仓；源审核、独立输入校验烟测支持fail-closed；但**Chat原字节服务器HTTP亲自复跑是后续独立验收缺口，正式部署仍HOLD**。
- 真实W8 GET/vintage/自然评分仍0，缺外部获准采集和独立信任根；S1持续真实采样与手机到达回执未验证，A6无经授权/核验的真实账户输入；PIT和预测优势没有正式验收。不得在页面用绿灯伪装。
- **下一Work阶段：S1实际有状态运行服务、持续监测心跳/异常及W6动态读取合同**，并要求Work输出可供Chat精确重建/独立HTTP复跑的完整候选文件与可复跑fixture/日志。若网络或Windows受限，保留严格标记的只读模拟流与`BLOCKED`，不要求用户下载ZIP/手动Windows。
- 此后由Chat继续独立审计；正式版`20261113.3`不变，账户和交易权限恒定拒绝。

`PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`.
