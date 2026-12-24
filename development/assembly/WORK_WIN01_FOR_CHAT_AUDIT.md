# WIN01定点交接

基线85e10232842d2e6248546bd77e3c6fd6cbd385a3；独立分支work/win01-zero-get-recovery-20261124。

- 原ZIP SHA256：1c81f15d88ab200872acc88a9586d7a7cb326068e295d71dc349191aa84bfc64。
- 原数据库SHA256：11c6d9c949844820f14d1703163e4c110d69ca958456571a3c1d010b7edbf5d8。
- 四轨1196根、六份收据、124801字节成功响应体已逐项核验，四根未闭合原始柱未入历史。
- Linux零GET真实回放：Blocked / BLOCKED_BAR_SOURCE_MISSING；完整堆栈在原始报告exceptions。
- 原Windows泛化BLOCKED_READ_OR_EVIDENCE_ERROR未在本机复现；附件没有原堆栈，不编造根因。
- 新增Windows零GET入口，可捕获原冻结函数吞掉的异常，并尝试原Windows路径的只读诊断。
- 非冻结HTTP/预检超时改20秒；现有收集器只增加经过验证的子集参数，定向2轨，默认6轨合同未重写。
- 新库通过冻结Bus与Writer复制原始资料；新补采缺授权即拒绝，不触发传输、不创建采集DB；旧WIN01号明确耗尽。
- Evidence仅对白名单普通未跟踪产物分类；真正Git脏状态仍报告，源码和受跟踪变更继续拒绝；未关完整性检查。
- 原115项保持，新增8项；123项实际运行通过，退出码0。没有修改原测试断言或79项冻结核心。
- 定向恢复正例使用明确的注入传输，不是新增真实行情；实际新GET=0，AUTH_EXHAUSTED保持。
- Windows原生NOT_RUN；本轮状态为数据保全与入口工程候选，原Windows具体异常仍需原生堆栈，交Chat裁决。

源码差异、失败日志、实际审计JSON、完整123项输出和冻结摘要均在evidence/win01-zero-get。
Windows入口RUN_WIN01_ZERO_GET.cmd，说明WIN01_README.md。交付后停工，不执行新采集。
