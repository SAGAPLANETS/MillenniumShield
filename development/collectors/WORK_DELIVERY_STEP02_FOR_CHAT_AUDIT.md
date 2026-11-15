# Act 1 / Step 02 — Work → Chat 独立审计交接

基线 `1f7ac39e9fb36faafd410fc038c6eadd120d30d3`；目标分支 `dev/act1-data-bus-and-collectors`。此报告、直属代码及原始日志提交 Chat 复核。Step 03 未启动。

| 层级 | 裁决 | 证据 |
|---|---|---|
| Mock 采集及迁移 | PASS / WORK_SELF_TEST_ONLY | 9 项，含 180 秒断网、过期重复、重启补采、交易场所日线、行情身份、Funding、原始收据和事务回滚 |
| Step 01b | PASS | 未改测试，11 项，包括 WAL 读写竞争、checkpoint 与回滚 |
| A6/W6/S1/W8 冻结回归 | PASS | 原 A6 回放、三组 A6 单测、7 个 localhost HTTP 回归和 S1/W8/A6 共存原样执行。W8 为冻结 SQLite/Vintage 只读回归，未重新训练或发报 |
| 公开市场真实 GET | BLOCKED_REAL_SOURCE | Work 允许域不包含 OKX；只核阅官方文档，未调用行情端点；真实 GET=0 |
| Windows 原生 | NOT_RUN | 本轮只有 Linux Python 3.12；未声称实际采集或持续运行通过 |

## 合同

- 快轨各合约分别读取 ticker 的 `last/ts` 与 mark-price 的 `markPx/ts`。ticker `ts` 是报价快照生成时间，不是最后一笔成交的时间。简单轮询不是逐笔 Tick 记录。快轨从未持久化成交量；已闭合 SWAP Trade K 线的 `vol` 原样保存（张），币种量及计价币量可查原始响应。Mark 没有成交量。
- 慢轨每 15 分钟检查 `15m,1H,4H,1D,1Dutc`；两种日线不同序列，分别按 UTC+8 与 UTC 校验开盘。成交价 K 线仅 `confirm=1` 可进入历史；每次收集的覆盖和缺口有独立审计。OI、预测资金费、已结资金费分别保存；实结只收 `realizedRate`，不回退到 `fundingRate`。预测 Funding 的目标结算时间按交易所字段，不假定 8H；提交后的实结状态还检查已观测目标时间，保留 15 分钟发布宽限，未知日程不标为新鲜。
- 快轨 120 秒基于来源事件时间；旧响应和重复数据不延长。慢轨 K 线宽度加 15 分钟宽限，OI 和预测 Funding 为 30 分钟；它们与快轨互不覆盖。请求错误和响应体独立录入。来源首次公开时间未知保持 NULL；接收时钟不能代替独立 PIT 证据。
- 公共 HTTPS 白名单仅 `www.okx.com` 的六个固定 GET 路径及两个合约，不允许重定向、代理、私有账户或交易操作。串行固定最短 250ms，单次最多 5 秒 socket 超时；仅超时/传输错误、429 和 5xx 至多重试一次并等待 2 秒。关闭监测可 Ctrl+C。上限为默认每轨 4 页、每页 100 根；缺口超出预算/保留期依然可查询，不插值。无既有轨道时仅从最近三个闭合周期建立起始覆盖，不代表完整市场历史。实际调度尽力而为，阻塞请求及休眠可造成延迟，快轨独立变盲。
- v2 增量表：`market_snapshots`、`collection_scans`、`collection_gaps`。v1 迁移 SHA256 `2265359b9aec344ee6e08b9e89ba7f7f885e362a617248028d02b76e92e67a7d` 未变。v2 迁移 SHA256 `0b4f8fc9bacd9c7b33962e1f61810a980ce29116eeba292972608ef071841fef`；构建后的 schema SHA256 `cdf122ba9c82cd3d2b3eeb28380fb38f5018fe9a86576ec39f163fa4f20f407e`。SQLite integrity_check=ok、foreign_key_check=[]、journal_mode=wal。失败迁移回滚保留 v1；成功升级不支持直接降级，需使用未升级的原备份。
- 限一进程/执行域监听并计量，避免与同一 IP 的其他采集进程争用平台限流。运行须由有权方在独立执行端核验批准的来源、次数、有效期和所用环境。CLI 中 `--approval-record` 仅引用可审计批准，不是授权生成器，也不校验外部批准真伪；不得凭该参数在受限执行域发起请求。

## 复现与证据

`bash development/collectors/replay.sh NEW_OUTPUT_DIRECTORY` 在 Linux Python 3.12 上运行原始测试与回放。输出包含命令、stdout/stderr、各退出码、`mock_receipts.json`、SHA256SUMS 和 localhost HTTP 原记录。模拟收据标记 `SYNTHETIC_REPLAY`，真实模式数据库不能混入合成来源。候选在适用批准后可于普通 Python 3.12 终端使用 `python development/collectors/crypto_collector.py run --db millennium_shield.sqlite --approval-record APPROVED_ID --cycles 3`；只读状态用 `status --db millennium_shield.sqlite`。使用独立本地磁盘库，避免直接对冻结历史证据运行迁移。

保留 PIT_VALID=0、REAL_ACCOUNT_VALIDATED=NO、PREDICTIVE_EDGE=INSUFFICIENT_EVIDENCE、FORMAL_TRADE_PERMISSION=DENY、AUTO_TRADE=PROHIBITED。仅 Work 自测，待 Chat 独立复审。
