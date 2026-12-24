====================================================================
  千禧年之盾 1.0（MillenniumShield Unified v1.0）— PyCharm 整洁成品版
====================================================================

【1. 先看这一条：怎么运行？】
  1) 用 PyCharm 打开当前文件夹：H:\MillenniumShield_Unified\MillenniumShield_v1_0
  2) 点开根目录的 run.py，直接点右上角绿色 ▶ 按钮即可运行！
  3) 无需配置任何环境变量、无需交易所 API Key、零额外网络请求（NEW_GETS=0）。

【2. 目录结构一目了然】
  - README_先看.txt       本说明文件
  - CHANGELOG.md          完整开发者日志（作者手记 + 底座构建、多轮审计到 7/7 封箱全记录）
  - knowledge_base/       金融与政治经济学知识库（资本论、经济学基础、时空流动性、多年研究库脚本）
  - run.py                总入口（交互菜单：自检 / 概率计算 / Day 7 封箱回放 / 结项总账）
  - barrier_calc.py       条件触达概率 & 波动分布分析快捷入口（直连多年历史库，零联网）
  - alert_replay.py       Step 10 微观告警 & Day 7 封箱只读回放快捷入口（NEW_GETS=0）
  - closeout_viewer.py    查看 7/7 结项指标 & Ed25519 发布清单验签状态
  - development/          千禧年之盾 1.0 完整核心引擎与测试套件（对应封箱提交 7156931）
  - archive_v1_0/         7/7 正式结项归档报告、SLO 总账 JSON、SHA256 指纹与 Ed25519 签名
  - scripts/              Windows 运维与采集启动脚本（CHECK_HOST_READY / START_UNIFIED_SUSTAINED 等）

【3. 安全门状态（1.0 全锁定，只读研究与风控预警，绝不自动交易）】
  - PIT_VALID               = 0
  - STEP05_REAL_FORECAST    = ABSTAIN
  - STEP06_REAL_ROUTE       = WAIT
  - FORMAL_TRADE_PERMISSION = DENY
  - AUTO_TRADE              = PROHIBITED

【4. 隐私与隔离说明】
  - 本目录为纯净 1.0 成品展示/使用版，不含任何个人推送密钥（Bark 私有守护位于仓库外独立目录），
    不含任何私钥或交易凭证。
  - 原始 Git 冻结工程仍完整保留在 H:\MillenniumShield_Unified\p1-unified-integration。
====================================================================
