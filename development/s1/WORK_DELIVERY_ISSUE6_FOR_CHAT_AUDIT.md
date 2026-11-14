# S1 Issue #6 · Work → Chat 独立复审

**离线运行与本机 HTTP PASS；真实 S1 采集与设备送达 BLOCKED；正式发行 HOLD。** 分支 `dev/s1-runtime-w6-20261114`，承接审计与工单提交 `085b7f8bff0c474c4f3830f8f8c0860c6c258e02`。只改开发路径，不改主分支、20261113.3 或冻结核心。

| 项目 | 实测裁决 |
|---|---|
| 独立 S1 进程、9 个完整加速周期、重启 | PASS。前 3 周期后正常停机，重启完成后 6 周期；双流各自审计，游标持久化，仅 1 条行动告警。 |
| 采样异常和恢复 | PASS。同一 bar 重复不刷新；空页、漏柱和过时未确认柱进入 BLIND；新双流正常样本恢复。新样本恢复不等于市场安全。 |
| 心跳、单写者、退出 | PASS。并发进程退出 2，正常停机 0，SIGKILL -9 后 HTTP 判盲，重新运行正常；进程被暂停但仍存在时，心跳超过 5 秒亦判盲。 |
| W6 动态真实 HTTP | PASS，4/4 集成测试。运行、停机、盲态、恢复以及坏哈希、伪报 LIVE_OK/设备送达、过期、截断或符号链接均有响应原文。W8 DENY 和 A6 未核验维持。 |
| Issue #5 原字节 | PASS，7/7，Git blob 校验后独立目录实际启动；当前 W6 原用例另跑 7/7。包括 GET 首页/API/CSS、非法 Host 403、路径 404、写入 405、拒绝非回环绑定、HTML 注入、SHA 和台账篡改。 |
| 冻结 S1 原重启测试 | PASS，4/4，模拟传输。 |
| 真实 S1 | BLOCKED / REAL_SOURCE_NOT_ADMITTED，真实 GET、POST、送达均 0；仅冻结配置 ETH Trade/Mark，BTC NOT_CONFIGURED。 |
| Windows 及设备实测 | NOT_TESTED；Linux /proc 用于本地 PID 与启动标识检查。 |

[原始进程记录与 HTTP](evidence/http)、[机器可读九周期对照](evidence/timeline.json)、[原 Issue #5 报文](evidence/issue5-http)、[当前 W6 回归报文](evidence/current-http)、[W6 差异](evidence/w6.patch)。各套 stdout/stderr/exit 和原始冻结检测器 journal 均保留。状态单文件哈希不是外部身份认证；即使重算本地 SHA，也不能获取实时或送达资格。新 schema 中局部存活只代表本地产生心跳，不代表市场已准入。无数据、演练、真实来源自报未验证三类均不能推出 LIVE_OK。原子状态文件同目录临时文件刷盘后替换；读取不执行其中任何命令。序列审计与原始模拟响应随每轮日志保留。硬退出最多会留下最后一份快照；进程身份失效或心跳超时都判盲。

源码身份 SHA256：Runner `e5cdcf09c822c60af00cf1f36654b5d78b1cd055134dc64e53e244dec761ad1b`，W6 入口 `94a18214b69f2e62a90f3e5346b4cdc828333bbc12ef823dc6ea7836800b6847`，W6 状态适配 `fb6dd593b8d7c65a4c82a9259e1b9186cc9415dc18bfd2d3e4f22ab38d56f324`。冻结 ZIP SHA256 `a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316`，检测器 `d1734f64b0642b9a9951965b3cfa9ca49d93344a55529aa9a1d4e3846d9b1b40`，冻结运行核心 `268906c4ae990b5aed35ce2db089c4a2bb4b0fe731ec2087416d74cca68d10b0`。Issue #5 原 workbench / evidence_adapter / test_http.py Git blob 为 `c19157a1ab6c64b0d9b2cfdc8723c3ff6f2fc3c6` / `c99899d7889f976d9eff0808d5292dfa709a0593` / `703690452f27b0d26926b725496874ff619b4a0b`。原始只读游标和预测／账户输入不被 S1 写入。

从完整 Git checkout 的仓库根运行 `bash development/s1/replay.sh /new/evidence-dir`；冻结 S1 包与原 Issue #5 输入字节均随仓，W8 的 gzip 分片仅为存储，解压后比对 pins。Work 在无 Git checkout 的工作目录使用连接器取回并比对原 Git blob 后逐套实跑；一键脚本用 `git show` 替代这一步。手动演练如下：

```bash
python -I -B development/s1/runtime.py simulate --package development/s1/fixtures/AEGIS_S1_LOCAL_ONECLICK_20261113.zip --out /new/s1-run --cycles 3
python -I -B development/w6/workbench.py --s1-runtime /new/s1-run
# 可在另一终端以相同目录重启，--cycles 6；SIGTERM 或 Ctrl+C 停止。
```

此候选有固定九条加速场景且仅离线运行；没有真实连续采样 SLA、批准发证或设备送达。复跑前用新目录，不删除旧证据。无须用户 Windows 参与。维持 `WORK_SELF_TEST_ONLY / PIT_VALID=0 / REAL_ACCOUNT_VALIDATED=NO / PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE / FORMAL_TRADE_PERMISSION=DENY / AUTO_TRADE=PROHIBITED`。
