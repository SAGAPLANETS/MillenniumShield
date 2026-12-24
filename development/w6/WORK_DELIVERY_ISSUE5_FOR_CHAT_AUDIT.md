# W6 Issue #5 · Work → Chat 独立审计交接

**裁决：Linux localhost 只读集成 PASS / 合成证据 PASS / 真实 W8、S1 持续监测和送达、A6 真实账户 BLOCKED。** 开发分支 `dev/w6-unified-readonly-20261114`，父提交 `47d5a3a643693847ff69d2eafe0dc3000d67f9b5`；本报告由交付提交直接绑定，最终提交 SHA 见 Work 回执。正式 20261113.3 及冻结模型未改动。

| 路径 | 实际运行和状态 |
|---|---|
| 统一工作台 | CPython 3.12 实际 subprocess 绑定 127.0.0.1 临时端口；GET 首页/API/CSS 返回 200，页面有 S1、W8、A6 三个区，没有 script。 |
| W8 | 读取 Issue #4 真实存在的离线合成 SQLite，5 个期限逐一验证链、发行与目标窗口，checkpoint 5；真实 0，方向 ABSTAIN，未校准，不呈现概率结论。 |
| S1 | 从 S1 原包读取原生合成告警报告及配置，Trade/Mark 真实状态均未验证，手机 `DELIVERY_UNVERIFIED`；无外部推送。 |
| A6 | 冻结原始演练输出 2 窗口、10 行、5 动作的权益/保证金/仓位与风险锁定投影；该原件的受管方向是 LONG，适配器接受冻结 LONG/SHORT 枚举。历史未验证路径只显示身份，不回显财务字段；账户保持 `ACCOUNT_NOT_VALIDATED`，真实强平价不可用。 |
| 真实 HTTP 专项 | **7/7 PASS**。覆盖无输入、仅 W8、三种演练、历史未验证 A6、伪报 S1 送达、坏哈希、未来数据、过期、重钉 SHA 后链仍篡改、错目录、HTML 注入、非本机 Host/绑定、未登记路由、POST/PUT/DELETE/PATCH 405。退出 0 的启动/关停和每条实际 HTTP 请求/响应见证据目录。 |
| 冻结回归 | 正式 W6 快照命令退出 0；S1 重启门禁 **4/4**（模拟传输，不发送请求）；A6 原包离线集成 **4/4**（原测试使用 Linux 测试 shim，包括其冻结 W6C 回环 HTTP）。 |
| 浏览器、Windows | Chromium 实际 localhost 截图尝试退出 134：进程创建 socket/ptrace 被执行环境拒绝。无截图，保留实际 HTML 响应和结构断言。Windows 原生 NOT_RUN。 |

首次 HTTP 测试 5/6：断言把不存在的输入目录当作目录内缺文件，实际正确返回 `INPUT_PATH_INVALID`；依据该区别修正断言后复跑。最初摸底发现冻结 W8 哈希非紧凑 JSON；适配器已改用冻结 W2 的缩进及终止换行规范，未改台账或模型。

**来源核验。** 正式 W6 `updates/v20261113.3/files/apps/w6/w6_status.py` 原样存于 dev 的 vendor，SHA256 `14c86801496503faefb8741e2b66bb6f53c3d988242c243edf1ba66b78725b81`，启动显式核对并复用其 HTML 转义。S1 `AEGIS_S1_LOCAL_ONECLICK_20261113.zip` SHA256 `a82dffe0ba42658685983f90f47082dde32a199caa17555ce01c1d657b8d5316`，包内 SHA256SUMS 全部匹配。指定 `AEGIS_A6_W6_FULL_CANDIDATE_20261114.zip` **MISSING_SOURCE**，使用可获得的 `AEGIS_A6_W6_INTEGRATED_SOURCE_ONLY_20261114.zip`，SHA256 `a7a5d8e23a1f651cef6e616bf03ed897a9bc8e7f6c7321b1433d14b65bbbd503`；清单 196 项核对全匹配。W8 台账 SHA256 `c83e9409eff819179cb5f789cd6739964e098a71b0e439667d913f40a650c4bf` 与 Issue #4 演练报告所载一致。真实原始资产不在这套演练中。证据版本/哈希不赋予合法采集或信任资格。

**复现。** [启动和提取演练说明](README.md)、[演练文件哈希](fixtures/demo-pins.json)、[完整测试与 HTTP 证据](evidence/issue5)。[首页 HTTP](evidence/issue5/http/test_all_dom_and_state.page.http) · [状态 API HTTP](evidence/issue5/http/test_all_dom_and_state.http) · [原始测试日志](evidence/issue5/http.stderr)。正式 W6 快照命令为 `python -I -B vendor/w6_status.py --home <临时目录> --no-open`，临时目录包含 `active.json`。S1 在原包根用 `PYTHONPATH=runtime python -B -m unittest discover -s tests -p test_restart.py`；A6 原包根用 `python -B -m unittest -v offline_test`。

**交接。** W8 仍缺独立信任根；S1 仍缺真实持续运行和独立设备送达；A6 仍缺经核验账户输入。服务和接口始终只读，没有交易 API、自动交易、外部行情请求或通知。由 Chat 独立复核本提交与 HTTP，再决定部署或真实数据下一步。

`WORK_SELF_TEST_ONLY` · `PIT_VALID=0` · `REAL_ACCOUNT_VALIDATED=NO` · `PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`
