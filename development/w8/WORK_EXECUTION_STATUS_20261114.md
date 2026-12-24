# W8 实际研发记录｜2026-11-14

关联工单：[Issue #2](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/2)

## 本轮已执行的实际操作
1. 从 W8_ONECLICK 原源码恢复隔离开发根目录，保留正式文件未变。
2. 在开发分支提交 `development/w8/candidate/roles.py`，只修改 `admitted_pair()` 的双资产轴比较：原始文本列表比较改为 `x.time()` 后的UTC时刻比较。不删行、不取时间交集、不修改冻结依赖、不放宽数据质量门禁。
3. 提交 `development/w8/tests/test_clock_axis.py`：标准双资产、相同UTC不同时钟写法、真正差一根小时bar、接收回执同义不同字符串仍FAIL-CLOSED。
4. Python 3.13、隔离原始依赖，运行官方原8个W8_DATA_02测试 + 4项聚焦检查（聚焦检查在本地实现同一四个逻辑断言）。

## 可复核结果
- 原 W8 DATA02回归：**8/8 PASS**；测试包含5个期限的合成回放及不可变账本，并非真实前瞻发行。
- 边界测试：**4/4 PASS**（全为合成）；原版对于同一UTC而不同ISO表示触发 `CROSS_ASSET_AXIS_MISMATCH`，开发候选接受同义时间；真正相差1小时仍拒绝。
- 正式 `20261113.3` `roles.py` SHA256：`9dfa4b1d53eced63dbef9b2118f4af980179d313492717942a1b0babfe17474b`（不变）
- 本地候选 `roles.py` SHA256：`35f841bf64942974a4af8bbca21d0018b308619e7b12b63254bc33ec9fa531e1`
- 本次没有访问真实交易所、没有读写用户账户、没有新增/变动正式 release 版本。
- **边界局限**：W8 frozen `visible_source()` 与 DATA02 `admitted_pair()` 仍对收据 `source_received_at_claim/available_at_claim` 做原始字符串相等比较。正常DATA01导入器从同一个回执复制这两个字段，未证明导致实际故障；此处保持fail-closed，等待跨模块验证，不宣称已全面解决双时钟问题。
- **端到端局限**：一次重构的人工合成真实形态全链路演练因训练计算超过120秒未完成。本次无真实原始用户Windows响应、无真实vintage发行、无正式后验评分；不可报告为PASS。
- Gemini所担心的训练索引int/str键直接异常在当前下游已转换回int；truth_score的预发行锚点假设与现有 target_for 目标区间不一致；在工单中列为检查而不是预设Bug。

## 下一步 Work 执行（工单#2已有详细操作）
- 使用现有冻结源完成真实格式回执重放（如果原始字节可取，否则保留RAW_WINDOWS_CAPTURE_NOT_AVAILABLE）。
- 检查两处 receipt 字符串逻辑是否真正引发错误；如果需要修复，必须跨 `roles` 与冻结下游论证，不得单独放宽时钟门禁。
- 在完整链路测5个期限的发行/ABSTAIN、不可变账本、原始快照；核查首小时覆盖缺口和真实评分资格；对重拟合性能给出实际执行耗时与阻断判断。
- Chat独立复跑后再考虑 release。**不得将工单、分支提交或离线8/8+4/4冒充真实预测发行成功。**

状态：`DEV_CODE_COMMITTED_AND_TESTED / RELEASE_HOLD / LIVE_VINTAGE_ZERO_AS_LAST_KNOWN`。
