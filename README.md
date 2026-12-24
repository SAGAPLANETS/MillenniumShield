# 千禧年之盾 1.0（MillenniumShield Unified v1.0）

严格因果、故障闭锁（Fail-Closed）、零自动交易的加密市场微观结构监测、条件概率评估与 7×24 实采归档系统。

> **安全门状态（1.0 全锁定）**  
> `PIT_VALID=0` · `STEP05_REAL_FORECAST=ABSTAIN` · `STEP06_REAL_ROUTE=WAIT` · `FORMAL_TRADE_PERMISSION=DENY` · `AUTO_TRADE=PROHIBITED`

---

## 快速开始（PyCharm / 命令行直接跑，零联网 `NEW_GETS=0`）

```bash
python run.py           # 交互式总入口菜单
python run.py --check   # 一键运行完整离线自检（27 项核心单测 + 结项总账 + 封箱回放）
```

## 目录结构（清爽成品布局）

| 文件 / 目录 | 说明 |
| :--- | :--- |
| `README_先看.txt` | 中文大白话快速上手说明 |
| `CHANGELOG.md` | 完整开发者日志（作者手记 + 从 12 月底座构建、Codex 复审到 7/7 结项全历程） |
| `knowledge_base/` | 研究级可证伪知识库（10 卷体系：11 大宏观危机库 + 16 大极端事件与制度失效库 + 6 大基础支柱 + 汇率保卫战与黑天鹅微结构专题 + 一键可复现统计脚本 `reproduce_kb_stats.py`） |
| `run.py` | 一键总入口（PyCharm 打开点右上角 `▶` 即可运行） |
| `barrier_calc.py` | 条件触达概率 & 波动分布分析快捷入口（纯 stdlib，零联网） |
| `alert_replay.py` | Step 10 微观告警 & Day 7 原子封箱库只读回放（`NEW_GETS=0`） |
| `closeout_viewer.py` | 查看 7/7 结项指标 & Ed25519 发布清单状态 |
| `development/` | 千禧年之盾 1.0 完整核心引擎与测试套件（源封箱提交 `7156931`） |
| `archive_v1_0/` | 7/7 正式结项归档报告、SLO 总账 JSON、SHA256 指纹与 Ed25519 签名 |
| `scripts/` | Windows 运维与采集启动脚本（`CHECK_HOST_READY.ps1`、`START_UNIFIED_SUSTAINED.ps1` 等） |

## 1.0 核心里程碑（7/7 结项）

- **7 天 24 小时实采**：`7/7` 满额 `DURATION_LIMIT` 完成（`167.96h`），累计 `28,723` 根闭合 K 线、`32,085` 条快照、`4,134` 条衍生品数据，0 崩溃 / 0 时钟断层退出，`7/7` 数据库 `PRAGMA integrity_check = ok`；完整封存 `2026-12-23 21:30` 美国 11 月核心 PCE（`+3.4%`）实战。
- **Codex 三轮独立复审闭环**：Step 10 全天候微观监测引擎（含 `LIQUIDITY_SWEEP_TRAP`、`FUNDING_CROWDING`、`DEAD_WATER_BREAKOUT` 及时间对齐全凭证 `TRADE/MARK` 偏离 `BASIS_DISLOCATION`）全部 P1/P2 问题清零，全量回归 **`109/109 OK`**。
- **隐私严格隔离**：不包含任何个人推送 Key、交易私钥或本地敏感配置。

详细 7 天审计总账与防篡改验签指纹见 [`archive_v1_0/V1_0_CLOSEOUT_REPORT.md`](archive_v1_0/V1_0_CLOSEOUT_REPORT.md) 与 [Releases (`v1.0.0`)](https://github.com/SAGAPLANETS/MillenniumShield/releases/tag/v1.0.0)。
