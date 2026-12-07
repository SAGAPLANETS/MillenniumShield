# MillenniumShield 日常操作手册 (`README_OPS.md`)

> **安全边界提示**：本系统当前保持只读采集与离线/纸面研究模式（`PIT_VALID=0`、`STEP05_REAL_FORECAST=ABSTAIN`、`STEP06_REAL_ROUTE=WAIT`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`），**不包含私钥，也不会执行任何真实下单**。

---

## 0. 推荐：V19 风格统一入口 (`RUN.ps1`)

只需要记住这一条命令，进入交互式中文菜单（`[1]`–`[8]` 覆盖体检、24h 采集、C++ 看板、7 天 SLO 汇总、网格爆仓压测、12 步纸面复盘、回归测试、停止任务）：

```powershell
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1'
```

也支持直接传 `-Action` 一行非交互执行：

```powershell
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action Check      # 主机体检
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action Start24H   # 自动体检并启动新一轮 24h
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action Dashboard  # 自动打开最新 C++ 指挥台
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action Status     # 7 天 SLO + 影子账本 + Step06 门控
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action PaperLoop  # 12 步纸面闭环复盘
& 'H:\MillenniumShield_Unified\p1-unified-integration\RUN.ps1' -Action Test       # 46 项离线回归测试
```

---

以下是底层单独命令参考（供排查或定制参数时使用）：

---

## 1. 主机开跑前体检（零 OKX 请求）

验证代理环境、Windows 时钟同步（双源 NTP ≤ 250ms）、插电不休眠、Ed25519 签名 Manifest、Git HEAD 与 24h 预算余量：

```powershell
& 'H:\MillenniumShield_Unified\p1-unified-integration\CHECK_HOST_READY.ps1'
```

看到 `HOST_READY_PASS (0 failures, 0 OKX GETs)` 即可启动采集。

---

## 2. 启动一轮 24 小时持续采集（后台独立运行）

启动后可以安全关闭 PowerShell 窗口、锁屏或关显示器，但**运行期间电脑不能关机、重启或休眠**：

```powershell
& 'H:\MillenniumShield_Unified\p1-unified-integration\START_UNIFIED_SUSTAINED.ps1' -ApprovalReference 'P1-SUSTAINED24H-DAY2' -Mode Sustained24H -LaunchMode HiddenProcess
```

如需手动提前停止，运行启动输出中打印的 `-StopGrant <grant_id>` 命令：

```powershell
& 'H:\MillenniumShield_Unified\p1-unified-integration\START_UNIFIED_SUSTAINED.ps1' -StopGrant <grant_id>
```

---

## 3. 打开原生 C++ Step 12 只读指挥台

将 `<grant_id>` 替换为启动命令返回的 32 位授权 ID（例如 Day 1 为 `d247935dd971430b9a9ba145ce035718`）：

```powershell
& 'H:\MillenniumShield_Unified\MS_UNIFIED_P0_20261205\bin\MillenniumShieldCommandCenter.exe' `
  --repo 'H:\MillenniumShield_Unified\p1-unified-integration' `
  --python 'C:\Users\admin\.vfox\sdks\python\python.exe' `
  --state 'H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\feeds\<grant_id>' `
  --live-rest
```

---

## 4. Track C：真实 OKX 合约网格防强平压测沙箱

无需联网，按 OKX 真实 `BTC-USDT-SWAP` / `ETH-USDT-SWAP` 合约面值、5 级分级 MMR 与标记价格强平公式演练 `-10% / -15% / -20%` 极端行情：

```powershell
Set-Location 'H:\MillenniumShield_Unified\p1-unified-integration'
C:\Users\admin\.vfox\sdks\python\python.exe -B -m development.step08.track_c_stress `
  --instrument BTC-USDT-SWAP --side LONG_GRID `
  --lower 42000 --upper 53000 --grids 12 --ref 47300 `
  --margin 10000 --leverage 2 --contracts-per-grid 3
```

---

## 5. 每轮 24h 结束后的汇总与 12 步纸面复盘

### 5a. 汇总至 7 天 SLO & 持久影子账本（幂等，可反复执行）

```powershell
Set-Location 'H:\MillenniumShield_Unified\p1-unified-integration'
C:\Users\admin\.vfox\sdks\python\python.exe -B -m development.collectors.p3_slo_aggregator `
  --capture 'H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\captures\<grant_id>' `
  --ledger 'H:\MillenniumShield_Unified\MS_UNIFIED_P0_20261205\p3_status\shadow_forward_7d_rolling.sqlite'
```

### 5b. 跑一轮完整 12 步纸面闭环复盘（`PAPER_SIMULATION_ONLY`）

```powershell
Set-Location 'H:\MillenniumShield_Unified\p1-unified-integration'
C:\Users\admin\.vfox\sdks\python\python.exe -B -m development.assembly.paper_closed_loop_v2 `
  --capture 'H:\MillenniumShield_Unified\MS_REST_LIVE_RUNTIME\captures\<grant_id>' `
  --out 'H:\MillenniumShield_Unified\MS_UNIFIED_P0_20261205\p3_paper_closed_loop_latest'
```

---

## 6. 离线全量回归测试（45+ 用例）

```powershell
$env:PYTHONTZPATH='H:\MillenniumShield_Unified\p1-unified-integration\development\collectors\rest_timezone'
Set-Location 'H:\MillenniumShield_Unified\p1-unified-integration'
C:\Users\admin\.vfox\sdks\python\python.exe -B -m unittest `
  development.assembly.test_paper_closed_loop_v2 `
  development.step06.test_p3_slo_expansion_and_unlock `
  development.forecast.test_p2_math_remediation `
  development.forecast.test_external_event_quantifier `
  development.forecast.test_shadow_forward_ledger `
  development.step08.test_track_c_stress `
  development.collectors.test_p1_budget_and_launcher `
  development.collectors.test_p0_fast_skew_and_closed_loop `
  development.collectors.test_sustained_publication_adversarial `
  development.collectors.test_rest_time_engine `
  development.step10.test_step10_step12_integration -v
```
