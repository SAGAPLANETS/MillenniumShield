# W8 · Issue #2 · Work → Chat 独立审计交接

**裁决：离线集成 PASS（WORK_SELF_TEST_ONLY）；真实前瞻发行与真实到期评分 BLOCKED；Chat 独立审计 PENDING。**

执行范围：`dev/w8-gemini-redteam-20261114`，父提交 `288f360ec980b139c08ead4738b7bf6fd61e85c0`。改动限定在 `development/w8`。`main` 和 `releases/latest.json` 未编辑。读取到的正式版本为 20261113.3，latest.json SHA256 为 `7bade0f7ee0489f64634a88018a158c64c378f56be386967324aae5febf7b58b`。

## 定点改动与隔离证据

| 阶段 | 实际 roles.py SHA256 | 同一 UTC 小数精度的截止时间 | 同一 UTC 的收据字段 | 同一 UTC 的跨资产锚点 |
|---|---|---|---|---|
| .3 之前（ONECLICK 与 DATA-02 原件字节一致） | `329f895cd048d6474ff60ba3c6ae44f61972c7f2482814d63fc18142a3591347` | FAIL `DUAL_CLOCK_CONTRACT` | FAIL `LIVE_RECEIPT_REQUIRED` | FAIL `CROSS_ASSET_AXIS_MISMATCH` |
| 官方 .3 | `9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b` | PASS | FAIL `LIVE_RECEIPT_REQUIRED` | FAIL `CROSS_ASSET_AXIS_MISMATCH` |
| 分支初始候选 | `35f841bf64942974a4af8bbca21d0018b308619e7b12b63254bc33ec9fa531e1` | PASS | FAIL `LIVE_RECEIPT_REQUIRED` | FAIL `CROSS_ASSET_POINT_TIME_MISMATCH` |
| 本轮候选 | `c667274fb35f9ac8ba0b76c564112d48a8e1a92d8b6a09b2405a64a0364e4fcd` | PASS | PASS | PASS |

候选先验证原始记录哈希，再比较收据字段解析后的 UTC 瞬间。仅在冻结 Bridge 的单行校验视图中对齐字段拼写； W7 冻结接口的返回时钟在适配层规范化。保留原行、收据字节、源哈希、原始特征证据哈希和台账来源字段。`test_clock_boundaries.py` 的额外三个负控验证：实际差 1ms 仍拒绝；时轴真正差一根已知小时柱仍拒绝，不裁剪交集；原 300 秒收据延迟及 600 秒锚点过期边界不放宽。60 个运行时原有文件逐字节比对，只有候选覆盖层的 roles.py 不同；冻结 31 项依赖已在全链路入口验证。

补丁：[相对分支基线](evidence/work_20261114/roles.patch)、[相对正式 .3](evidence/work_20261114/official-to-candidate.patch)。[运行身份清单](evidence/work_20261114/runtime_source_hashes.txt)。审计原始 stdout、stderr 和退出码全部在 [evidence/work_20261114](evidence/work_20261114)。

## 实际运行结果

环境：Linux x86_64 6.18.57，CPython 3.12.14。三份继承脚本在初始基线实跑后复跑；全链路使用隔离副本，不访问网络、Windows 用户电脑或交易账户。

| 脚本 / 证据前缀 | 实跑结果 |
|---|---|
| `test_clock_boundaries.py` / `pre3.clock, before.clock, after.clock, fixed.clock` | 四种源码的 3/6、4/6、4/6、6/6；失败均有原 traceback |
| `test_clock_axis.py` / `clock.inherited, clock.fixed` | 初始与修复版本各 4/4；收据断言改为官方拒绝、候选接受且原行保持 |
| `test_roles.py` / `regression.inherited, regression.fixed` | 官方、候选各 8/8 |
| `test_offline_five_horizon_ledger.py` / `ledger.inherited, ledger.fixed` | 均退出 0，各 5/5 合成期限 |
| `test_w8_data01.py` / `data01.rerun` | 11/11（从 SHA 固定的 Bridge 原 ZIP 恢复 ONECLICK 没打包的首份合成示例后复跑） |
| `test_w8_bridge.py` / `bridge.fixed` | 19/19，包含未闭合输入、迟到、未来标签注入、稀疏弃权及不可变回归 |
| `run_raw_receipt_chain.py` / `raw.fixed` | 退出 0；五期限从合成响应到导入、计算、出版校验、写入、重启读回、候选评分全部贯通 |

保留失败证据：最初环境缺 `/usr/bin/time`（127，改用 Python 实测）；DATA-01 首次缺冻结示例（退出 5，未运行测试）；全链路首次错误比较含有时钟等级的两个 checkpoint 字典（退出 1），改为使用实际 `verify(saved_checkpoint)` 比对哈希头并逐份核对 payload。生产台账代码未修改。

## 五期限结果与窗口语义

使用 W8 冻结合成生成器：训练 1,728 根/资产，实际 `import_capture → normalize` 验证同一收据写入的两个字段完全相同；ETH/BTC 各 99 根闭合 1H 原响应、分别接收，段间缺 23 小时保留。合成时钟 cutoff `2026-09-16T01:00:20.123Z`，issued `01:00:30.123Z`，五期限起点均为 `02:00:00Z`。目标始于发行后的下一整点，紧接发行的未满一小时不属于 1H 目标；冻结训练标签也是特征锚点 +1H 开始。真实用户文案应写“下一整点开始的未来 N 小时”。

| 期限 | 成熟训练标签数 | 测试结果 |
|---|---:|---|
| 1H | 1654 | 合成预报、读回和候选评分 PASS |
| 3H | 551 | 同上 |
| 6H | 275 | 同上 |
| 12H | 137 | 同上 |
| 24H | 68 | 同上 |

各期限完整预测字段、目标、Vintage ID、预测对象文件哈希、模型状态哈希、候选评分 ID：[raw_summary.json](evidence/work_20261114/raw_summary.json)。[当前及未来合成原始响应、收据与逐期限评分对象](evidence/work_20261114/synthetic)。复现脚本输出可直接读取的 `raw_result/forecast_*.json`（完整对象包括训练与证据快照）、`raw_result/score_*.json`、`raw_result/synthetic.sqlite`。重复 append 没有新增记录，篡改 append 拒绝，重启读回 5 条并匹配原 checkpoint。五期限估计均标记 `UNCALIBRATED_FORWARD_RESEARCH_ESTIMATE`；独立小样本负控为 `INSUFFICIENT_MATURE_TRAINING`，未填概率。

到期前 1ms 的五次评分均拒绝；已到期但合成未来收据未收到的四个有效反例也拒绝。独立未来来源原始字节与标准化映射重验通过；追加一个字节的副本拒绝。合成路径另调用 `verify_imported_source`，因为 `candidate_score` 在合成模式不自动重验原始文件。五个结果均为 `SYNTHETIC_SCORE_ONLY`、`forward_score_admitted=False`；不写入正式评分台账。无真实自然到期结果。

实测五期限全链路墙钟 38.77s，拟合 26.56s，用户 CPU 38.30s，系统 CPU 0.41s，峰值 RSS 73,344 KiB。使用冻结适配器既有的每次拟合共用历史特征缓存，没有为提速放宽任何截止、延迟、采样或模型规则。该规模的合成样本未触发超时；真实训练规模和 Windows 性能均未验证。

## 复现、真实限制和下一责任方

从仓库根目录运行：

```bash
bash development/w8/tests/reproduce_work_20261114.sh /path/to/original-zips /path/to/new-output
```

脚本固定验证 ONECLICK、DATA-01、DATA-02、BRIDGE 各原 ZIP SHA256，使用隔离目录及本分支代码。原始 ZIP 均通过压缩完整性检查。另使用 `bridge.b.data()` 重读冻结档案：ETH/BTC 各 4,383 根，覆盖 2026-03-12 06:00 至 2026-09-10 20:00 UTC，质量检查 PASS，外部已知可用时间数均为 0。见 [archive.stdout](evidence/work_20261114/archive.stdout)。它们仅是既有研究档案，没有用于合成训练，也不能替代当前行情。

`RAW_WINDOWS_CAPTURE_NOT_ACCESSIBLE`：当前环境没有能核验 11/13 Windows 原始响应的资料；本轮真实 GET=0、真实 Vintage=0、真实评分=0、Windows 原生未运行。冻结 `W8_DATA_02/local.py` 的 `scope` 和 `validated_capture` 实现源码/机器/范围/证据绑定、独立接纳文件与原始字节校验；这是项目软件门禁，文件存在不等于外部授权。真实推进需要适用的外部批准和合格执行端、原始收据与独立接纳证据、发行当下新鲜的闭合锚点。若拟合或接纳使锚点超时，应弃权；不得补发或回填历史预报。之后单独审查自然到期评分授权。Chat 应从本提交复跑并独立裁决，暂不发布。

`PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`
