# PR24真实数据接入定点修复

业务起点：7ae5b652e4d358e9a36e0b8f1130d88ef964ee51（Draft PR24）。
本次只有HTTP正文判定、Gemini点火补丁合入及最小入口维护，不新增研究模块。

## Windows本机入口

需要已安装Python3.12；解压完整包后双击 RUN_OKX_ONCE.cmd。
默认只做DNS、TCP、标准证书验证的TLS预检，**行情GET为0**；不使用PowerShell策略Bypass。
预检失败返回退出码2并写原始报告；不会继续采集。
当前Work只能验证Python3.12离线逻辑和CMD调用合同，Windows原生执行仍NOT_RUN。

只有预检通过、Chat复审与本次新的六GET范围明确批准后，获准执行端才可运行：

`RUN_OKX_ONCE.cmd collect 实际新批准记录`

不要复制历史授权号，也不要把此文档或命令当作批准。精确申请范围见NEXT_6_GET_REQUEST_PENDING.json。
结果自动写到本机LOCALAPPDATA或临时目录下的MillenniumShield/Evidence，唯一目录，不反复搬运JSON。
目录放在源码树外，避免一次预检产生的证据导致下一次git洁净检查误阻断。
Git工作副本执行可继续使用原严格PowerShell入口；ZIP模式会明确报告git元数据缺失，仅验证固定来源清单，不能冒充Git或独立批准证明。

真实流程复用 OKX历史K线 → SQLite → 冻结Step04 → V1子进程HTTP验证。
保留原文、Date、时间、SHA、K线完整性、源身份、SQLite检查、退出码及失败记录。
即使链路通过，PIT_VALID仍为0，预测仍ABSTAIN、方向WAIT、交易DENY。

## 实际结果

- 原101项回归全部保留并通过（31总装+24Step04+6A+6B+20WebSocket+14哨兵）。
- Gemini点火7项及本次定点7项通过；组合115/115，Python3.12.14，退出码0。
- 修复前7项定点中4项失败，完整输出归档。
- 79项冻结核心字节不变。
- 云端DNS实际gaierror -3；TCP/TLS因DNS失败未运行；预检返回2，不冒称可采集。
- 真实行情GET=0，新增真实K线=0，Windows原生NOT_RUN。没有消耗或申请复用旧额度。
- 注入传输仅产生SYNTHETIC_IGNITION_PIPELINE_TEST_ONLY及合成证据包，不能生成真实成功报告。

当前提交是代码与入口候选。实际六GET必须等获准Windows执行端的预检通过后，再由有权主体批准新范围。
