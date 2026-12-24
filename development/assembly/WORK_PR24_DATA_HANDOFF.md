# PR24真实接入修复交接

起点：7ae5b652e4d358e9a36e0b8f1130d88ef964ee51；分支work/pr24-real-data-readiness-20261124。

1. 实际复现：真实http.client.HTTPResponse对象，Content-Length=7、实际读取7，原代码仍报INCOMPLETE_HTTP_BODY。
2. 最小修复：EOF时比较len(buf)与原声明长度；None和0正确处理，不放宽正文/全局预算。
3. Gemini原始补丁SHA256：899c02222853b88b88a3382164c39b6a0003d6d21640dedfcc6a04a3549a7415。
   原文从指定附件取得，摘要与其证据包声明相同。清单hunk与PR24冲突，未强行覆盖；仅重算实际变更成员。
   PR24四项A/B安全反例及原101项测试均保留。Gemini新增测试中仅将合成E2E的错误REAL成功断言改为SYNTHETIC，未删除其他断言。
4. 实际结果：原101项+Gemini7项+本轮7项=115/115，退出码0；修复前定点7项有4项失败。Python3.12.14/SQLite3.53.1。
5. 合成/真实分离：transport_factory注入永远归合成；没有真实成功文件/ZIP，真实GET数0。实际HTTPS才可进入真实链路成功分支，仍不提升PIT或预测有效性。
6. DNS/TCP/TLS零GET诊断：实际DNS gaierror -3；TCP/TLS未进入。新预检准确返回BLOCKED、退出2；没有清除受管标记、代理、换域名或绕过限制。
7. Windows：新增最小CMD封装既有点火器，无PowerShell策略改动。Python级故障注入与实际localhost子进程已通过；Windows原生NOT_RUN，不宣称已在老师电脑采集。
8. 79冻结文件一致，未改Bus、Step04数学、A6或交易内核；main/PR未合并，无新模型或采集模块。
9. 本轮没有新真实观测/K线。六GET申请范围已列出但NOT_GRANTED；实际执行端预检尚未通过，不能复用旧授权或现在发请求。
10. 下一门：Chat复审本固定代码 → 获准Windows预检成功 → 签发绑定本代码/ZIP及六端点的新批次批准 → 原流程采集并回传。

Git元数据在当前离线工作副本中不存在；Git来源身份来自实际读取的PR24固定源码及Git blob核验，不能称为本地Git checkout验收。
ZIP模式清单哈希不等于独立批准；所有真实数据结果仍需Chat独立核验。
完整原始日志、失败复现、云端预检、差异及冻结清单见evidence/pr24-readiness/。

保持WORK_SELF_TEST_ONLY、PIT_VALID=0、REAL_ACCOUNT_VALIDATED=NO、PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE、STEP05_REAL_FORECAST=ABSTAIN、FORMAL_TRADE_PERMISSION=DENY、AUTO_TRADE=PROHIBITED。
完成交付后停工，不新增市场GET。
