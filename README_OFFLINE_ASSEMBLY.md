# 完整版千禧年之盾：首套离线总装候选

状态：WORK_SELF_TEST_ONLY / OFFLINE_ASSEMBLY_RUNNABLE_CANDIDATE。等待 Chat 独立验收。

## Architecture V1 离线收据

在仓库根目录运行以下命令。入口会创建独立运行目录，打印 `run-receipt.json` 的路径后退出。

```sh
python -B -m development.assembly.app --run-offline --state-root offline-runs
```

可用 `--as-of` 指定带时区的截止时间，默认 `2026-11-21T08:03:00Z`。可用 `--case`
选择 SHORT、LONG 或 NEUTRAL，使用 `--target` 设置合成压力价格。运行需要 SQLite 的 STRICT/WAL
支持和 IANA `America/New_York` 时区数据。若 Python 无法加载该时区，设置
`PYTHONTZPATH` 指向本机已有的 IANA 时区数据库目录。完整性或运行错误写入收据，退出码为 2。
业务状态 `BLOCKED`、`ABSTAIN` 和 `WAIT` 可以出现在正常完成的离线收据中。

`development/assembly/architecture.py` 定义十二步顺序、依赖和状态契约。收据记录每步
输入来源、上游输出摘要、实际状态、原因和输出摘要 SHA-256。行情归档、合成账户和
合成哨兵使用各自的来源及时钟。工作台模式也使用该入口生成收据，可以通过
`/api/receipt` 查看。W8 的五期限和 S1 的演练记录经已有 W6 读取器核验。

集成回归使用 `python -B -m unittest -v development.assembly.test_pipeline`。
独立审计前的未完成事项见 `development/assembly/ARCHITECTURE_V1_OPEN_ITEMS.md`。

## 启动

Windows 10/11：解压整个包，在已获准安装 Python 3.12 的本机双击 `START_OFFLINE.cmd`。
无需 pip、PowerShell 执行策略、账户、密钥或网络配置。Windows 原生本轮未运行，不能称为已安装验收。

所有系统通用入口（在解压根目录运行）：

```sh
python -m development.assembly.app --port 8766
```

浏览器打开 `http://127.0.0.1:8766/`；只读接口 `http://127.0.0.1:8766/api/status`。
按 Ctrl+C 停止。端口占用时返回退出码2；可以显式换为 `--port 8767`。
每次启动新建独立 `offline-runs/<唯一ID>/`，不覆盖旧数据或历史预报。
运行目录应位于本地文件系统；不要将 WAL 数据库放到网络共享盘。

## 实际连通的接口

- 原 W6 `workbench.render()` 与本机 HTTP 架构保持原字节，外层适配增加总装区域。
- 原 Step05 Phase5 桥核验固定 Step02 原始ZIP、20条收据，并调用冻结 Bus 新建研究库；六轨共594根闭合K线，拒绝6根未闭合K线。
- 冻结 Step04 `evaluate()` 在归档接收时点及当前时点执行。99根不满足152根要求，输出 BLOCKED；没有伪造模型 READY。
- 冻结 W3 `vwma()` 计算真实历史描述统计，仅显示历史均值；不代替 Step04 门禁或预测。
- 冻结 Step05 `issue_payload()` 对两资产九期限生成准入拒绝结果。没有发行真实预报，没有训练、校准或到期成绩。
- Step06、Step07来自固定候选提交，在显著标记的合成夹具上实际调用方向路由及候选区间接口；这些候选没有被称为新获得正式验收。
- Step08 `evaluate_net_equity()`、Step09 `simulate_five_actions()` 通过冻结 A6 账本计算；下拉选择 LONG/SHORT/NEUTRAL 并修改假设终点后重新计算。
- 冻结 Step10-A `OfflineSentinel` 执行明确合成流。S1实时服务与Step10-B联网连接器不启动、不换标签、不发送通知。
- 原 W6 与 S1 的 localhost 回归另外实际执行，均保留原始日志。

## 数据身份与演练边界

真实归档：来源 `REAL_OBSERVED_UNVERIFIED`，仅 `RETROSPECTIVE_ARCHIVE_REPLAY_ONLY`；价格基准 Trade。
保留真实 `system_received_at` 和原文 SHA，未知官方首次发布时间继续为 NULL。
日线为原始 UTC+8 边界，用 UTC 显示，不当成 UTC 日线。
这些数据截至2026-11-15；页面明确 STALE，不是实时行情。

合成账号：仅复用既有 Step06/07/09 夹具，`SYNTHETIC_TEST_ONLY`。默认真实账户 NONE。
合成概率来自既有测试夹具，不能解释为 ETH/BTC 真实预测概率；与真实归档没有模型依赖关系。
五动作只是终点冲击条件比较，不是假设发生真实成交的完整路径回放。未来Funding未知。
CONTINUE 与 STOP_ADD 可因没有新增成交证据而相同。EXIT_REARM 仍不可执行。

## 测试与原始证据

```sh
python -m unittest -v development.assembly.test_assembly
python -m development.assembly.verify_runtime --out verification-new
```

`verify_runtime` 输出目录必须尚不存在，用于保留每次独立证据。
第二条命令实际启动、读取首页/API、切换三种合成方向、退出、重启，不访问外部行情。
`development/assembly/evidence/` 中有本轮实际运行输出、退出码、页面HTML、API原文、数据库和失败记录。

已执行：总装18/18；W6 HTTP7/7；S1运行HTTP4/4；A6 21/21。
跨模块原始回归223项：221通过，2失败。失败是冻结旧测试预期升级后仍为 v2/v3，但冻结 Bus 升至 v4。
没有修改旧断言或冻结迁移来制造全绿；详见 `inherited-tests.log`。

浏览器截图与点击：BLOCKED_ENVIRONMENT。Chromium 在创建本地socket阶段被拒绝，未进入页面。
提供真实HTTP返回的HTML供复核；它不是浏览器截图。没有伪造PNG或点击PASS。
本轮没有新建CI、没有真实市场GET、没有通知POST；GitHub/Drive只用于源码与工程证据交付。

## 安全与剩余阻断

`PIT_VALID=0`、`REAL_ACCOUNT_VALIDATED=NO`、`PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE`、
`STEP05_REAL_FORECAST=ABSTAIN`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`。

尚未通过：Windows原生、浏览器视觉/点击、真实持续行情、独立校准与发行、真实账户与强平精算。
本轮不合并main、不发布正式版本、不自动推进研发阶段。
