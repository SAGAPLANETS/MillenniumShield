# 迁移范围和结果解释

原工程 MillenniumShield_Unified 保留作只读来源。新工程本身无需通过 Python 路径加载原目录。旧版审计原件摘录存放在 audits，旧版的验收、运行天数、签名和白名单不自动继承到新应用。

| 旧版资产 | 新工程入口 | 验证边界 |
| --- | --- | --- |
| 多年 SQLite、7 个闭合批次 | adapters/importer.py、history_pack、行情中心 | 检查行数、来源、摘要。历史数据、回放和新采集分开存储。 |
| 行情总线、Step02–04 | development/bus、regime，workers/collector.py，services/quality.py | 公开 REST、闭合 K 线、修订、新鲜度和原始响应。每十分钟记录一次六轨可用性，按 UTC 每天 144 个预期采样点。 |
| Step05 概率和预测 | development/forecast、概率分析、研究中心 | 目标价触达和收盘方向是不同问题。滚动评分使用 V2、240 小时输入和 24 小时结果。弃权单列，基准 Brier 为 0.25。 |
| Step06–09 路由、生存、压力与防护 | development/step06 至 step09、风控中心 | 保留离线计算和审计测试。页面仅提供假设压力评估，没有下单接口。 |
| Step10 提醒 | services/events.py、workers/monitor.py、workers/telegram.py | 状态转换触发告警与恢复，通知按等级过滤，投递结果未知时保留供核查。 |
| 网格研究 | domain/grid.py、研究中心 | 做多网格的两种柱内路径模拟，考虑预留、费用、标记价格和资金费。逐笔成交顺序无法由 OHLC 唯一确定。 |
| 逆趋势、宏观 | workers/research.py、development/macro_cycle | 小时尺度的 0.5% 逆趋势观察不并入旧版 15 分钟评分。美国十年期国债收益率采用单边去趋势，未核验首次公开时间。 |
| 研究文献 | knowledge_base、知识中心 | 十篇文献保留历史表述和研究假设。 |

旧版独立运行器和一次性实验脚本仍留在原目录。新平台采用统一的服务和任务入口，未对每个旧实验逐项复现。实时采集的周期、签名、封存及实发均需要在目标系统单独验收。运行 `manage.py quality` 可查看新批次的诊断结果，未认证时返回 NOT_CERTIFIED。
