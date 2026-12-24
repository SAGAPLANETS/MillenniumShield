# MillenniumShield 数学与统计学专项研究任务清单

> **状态声明**：本清单所列 6 项研究任务均独立于当前离线集成候选版之外；本轮集成不替换冻结模型、不修改预测门禁（维持 `PIT_VALID=0`、`STEP05_REAL_FORECAST=ABSTAIN`、`STEP06_REAL_ROUTE=WAIT`、`FORMAL_TRADE_PERMISSION=DENY`、`AUTO_TRADE=PROHIBITED`），亦不重新标记任何历史研究收据。

| 编号 | 课题名称 | 现状问题定位 | 研究目标与方法 | 准入与冻结变更前置 |
| --- | --- | --- | --- | --- |
| MR-01 | 多时间尺度 Kalman 参数适配 | `step04_adapter.py:306` 对 `1H/4H/1D` 共用固定 `q=1e-6, r=1e-4`，导致 `1D` 实测新息标准差低估 4.2x–6.7x，产生虚假 `innovation_z` 休克与 CUSUM 告警。 | 推导按步长 `Δt` 缩放的 `q(Δt)`，研究因果滚动实现波动率归一化与 Student-t 似然，在真实多周期样本上检验标准化新息零均值/单位方差/Ljung-Box 无自相关。 | 涉及 `step04_adapter.py` 冻结变更申请（FCR） |
| MR-02 | R1–R4 与独立方向轴职责划分 | `aegis_w3_regime.py:146` 的 `R2` 使用无符号漂移比，不区分牛熊方向；`R4` 固定 48 根冷却。 | 保持 R1–R4 作为动力学结构轴，新增正交带符号方向轴（`1H/4H/1D` `BULL/BEAR/NEUTRAL` 与跨周期一致性矩阵），并研究 `R4` 新息恢复退出条件。 | 新增非冻结输出或 FCR |
| MR-03 | OU 拟合移动基准偏差修正 | `aegis_w3_regime.py:196-198` 用 `y_t - ln(VWMA_24)` 拟合 AR(1)，`W=24` 在纯随机游走零假设下仍产生理论 `ρ1 ≈ 0.9362`（虚假半衰期 ~10.5 根）及小样本 Nickell 向下偏误。 | 剥离短窗滚动均线回归基准，改用原对数价格含滞后项 ADF（MacKinnon 临界值）、真实协整价差或随机游走 Monte Carlo 差值检验 + Andrews 中位数无偏纠偏。 | 涉及 `aegis_w3_regime.py` / `step04_adapter.py` |
| MR-04 | 完整路径分布与网格权益仿真 | `step07/path_grid.py` 与 `step08/path_equity.py:155` 用 `P10/P50/P90` 三条单调折线等权（1/3）求均值，丢失往复震荡二阶变差且扭曲尾部概率权重。 | 短期验证 Pearson–Tukey（0.185/0.630/0.185）求积与尾部惩罚目标；中期基于真实 1m/15m 核加权历史路径集合仿真 `CVaR_0.05` 与交易所分级 MMR 强平概率。 | 仅影响研究链 `step07/step08` |
| MR-05 | 外部事件零冲击概率恒等性 | `external_event_quantifier.py:390-391` 用 `Φ(adj_ret/adj_std) - base_prob` 计算 `delta_prob`，在 `Δμ=0, Δσ=0` 时仍因基线非高斯而产生非零概率漂移。 | 改用 Probit 基线锚定平移法（`z0 = Φ⁻¹(base_prob)`）并按 `base_low/base_high` 比例缩放区间，确保零冲击恒等 `ΔP ≡ 0`；OOS 门槛提至 `p < 0.05` 且由独立只读档案校验。 | 非冻结模块，可直接立项验证 |
| MR-06 | 逆趋势模型样本量与真实 OOS 验证 | 合成 V2 研究因发行前过滤 80.2% 及脉冲构造问题，在 5/9 期限上 `n=0`、24H 上仅 `n=7`，统计功效严重不足，不能据此断言真实市场证伪。 | 先通过稳定 7×24 采集积累 >= 6–12 个月连续真实 `15m/1m` 数据（短期限独立窗口 `N_ind >= 115–460`），在 `countertrend_shadow.py` 并行盲发记录 `BASE_RATE` 与特征模型，使用 HAC Block-Bootstrap / DM 检验与 ECE 校准评估。 | 前置条件：24h 持续采集稳定运行并积累跨周期真值 |
