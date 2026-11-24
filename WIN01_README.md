# WIN01：原始证据保护与零GET定点恢复

业务基线：85e10232842d2e6248546bd77e3c6fd6cbd385a3。
当前 AUTH_EXHAUSTED。此前6次额度已耗尽，本轮新增行情GET=0。
不采用假设klines表的SQL补丁；冻结Bus、Step04、W3及其152根/TTL/闭合性/修订检查不变。

## Windows零GET执行入口

双击 RUN_WIN01_ZERO_GET.cmd（已安装Python3.12）。程序自动读取包内原始MS_WIN01证据，
核验1196根和全部6份原始收据，调用原冻结Step04，并记录被其捕获的异常类型、行号及完整堆栈。
报告和单一证据ZIP自动保存于本机MillenniumShield/Evidence目录，不用手动拼JSON。
如原Windows数据库仍在原记录路径且SHA相同，会额外对该原路径执行只读堆栈诊断；
否则明确标记路径缺失/变化。也可将原SQLite路径作为CMD第一个参数。
主数据库SHA与空WAL被检查；活动WAL不会被截断、重写或视为封存数据。
当前Work只有Linux，不能声称本次已经取得新的Windows原生堆栈。

## 已实际取得的事实

四轨BTC 1H/4H/1D、ETH 4H，各299根，合计1196。
原始原文SHA、HTTP Date、接收时间、OHLCV逐柱映射、连续性及SQLite integrity/FK均核验通过。
ETH 1H、ETH 1D缺失，对应原始TimeoutError。原件和旧失败收据均保留。

Linux零GET回放实际异常：Blocked: BLOCKED_BAR_SOURCE_MISSING，堆栈指向step04_adapter._series。
原Windows报告为BLOCKED_READ_OR_EVIDENCE_ERROR；本机没有复现同一个泛化错误，不能由旧JSON倒推堆栈。
这两者明确分开。没有据此修改SQLite URI、SQL查询或冻结Schema。

## 缺失轨道入口（当前禁止执行）

未来只有获得新的、明确绑定两轨的批准后，才允许：

`py -3.12 -m development.assembly.win01_recovery --collect-missing --new-approval-record 实际新批准记录`

旧TEACHER_APPROVED_6GET_20261124_WIN01已拒绝，不能复用。
入口复用现有PlanB/Backfill，只请求ETH 1H、ETH 1D，各一次；timeout=20秒，0重试，不重抓已有四轨。
原1196根和六份收据通过冻结Writer复制到新的v4研究库，再追加新收到的数据，旧原件不写入。
新请求计数上限2，旧请求6保持为历史已消耗量，不重置或伪装为剩余额度。
补齐后仍执行冻结TTL/收据门；已有轨道过期时继续BLOCKED，不自动扩张补采。
只有六轨完整且Step04允许研究计算时，才复用已有V1 localhost验证，不发行预测、不交易。
该命令不是授权；本轮只完成代码与使用测试传输的离线验证。

## Evidence目录

仅将根目录下未跟踪、普通且受限类型的Evidence文件分类为用户产物，保留路径、大小、SHA。
Git原始working_tree_clean仍为False；另报source_working_tree_clean。不是将脏工作树伪称为全干净。
受跟踪文件变化、源码/SQL/可执行脚本、符号链接、其他目录和超大文件仍阻断。
没有修改.gitignore或禁用Git/源码清单校验。

## 实测与限制

115项既有测试原样通过，新增8项定点测试通过，共123/123，退出码0。
最初超时测试夹具被真实受管构造门拒绝，失败日志保留；修正为全假HTTP对象的方法级测试，
未清除环境标记、未放宽构造门、未改20秒断言。不能把这个测试称为真实GET。
Windows原生仍NOT_RUN，原Windows泛化异常原因仍待原路径堆栈；不申报已经修复该未知原因。

PIT_VALID=0、STEP05_REAL_FORECAST=ABSTAIN、REAL_DIRECTION=WAIT、交易DENY、自动交易PROHIBITED。
