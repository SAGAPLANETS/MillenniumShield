# 千禧年之盾 · MillenniumShield

个人行情观察和离线研究系统。默认只在本机显示历史数据，所有页面都标明数据来源。只使用公开行情，不配置账户交易密钥，不下单。风险模拟和历史概率不代表真实账户结果。

## Windows 本机使用

在工程根目录双击 **Start.cmd**，浏览器打开 [只读指挥中心](http://127.0.0.1:8797/)。本机工作区已经建好 Python 3.13 的 `.venv` 并导入历史数据。全新副本需要系统提供 Python 3.13 和 pip，首次启动会按 requirements.lock 安装依赖。停止时在启动终端按 Ctrl+C。

需要提交研究任务或修改通知设置时，运行 **Admin.cmd**，再打开 [管理员入口](http://127.0.0.1:8798/)。初次运行请在私人终端设置至少 12 位的独立密码，用验证器扫描终端二维码，输入 6 位动态码，将 8 个一次性恢复码离线保存。系统仅有 owner，登录无需输入用户名。重要设置需要再次输入密码及新的验证码。管理窗口同时启动研究进程，关闭窗口会终止该进程。两个入口都禁用外部采集和 Telegram。请勿对外转发开发服务器。

| 页面 | 使用方法 |
| --- | --- |
| 总览仪表盘、行情中心 | 切换品种、研究库和旧版现场批次，查看收盘价、成交量及均线。时间按北京时间显示。 |
| 概率分析 | 设置目标价、期限，比较历史样本和模型估计，留意有效样本与拒答原因。 |
| 风控中心 | 调整假设参数进行压力测试。未读取交易所持仓。 |
| 告警中心 | 核对事件、恢复及通知投递记录。历史回放不产生实时通知。 |
| 研究中心 | 管理员可提交或取消 BTC、ETH 的离线回放任务，查看结果、参数和样本截止时间。 |
| 知识中心 | 浏览旧版十篇研究资料，按主题查阅。 |
| 系统管理 | 核对数据集、服务状态、请求预算、批次及审计记录，配置分级推送、日报和价格目标。 |

## 从旧版或独立数据包恢复

在空库中选择一种来源。已有数据的本机无需再恢复。以下均从本项目根目录运行。

1. 同机保留旧目录时，在 PowerShell 7 运行 `./scripts/stage-v1.ps1 -Source 'H:\MillenniumShield_Unified'`，再执行 `.\Start.cmd`。脚本复制一个多年库和七个已完成日批到 data/source，核对文件摘要，遇到活跃 WAL 或同名冲突会退出。启动器执行 migrate 和 import_v1，已导入的同摘要数据集会跳过。
2. 从交付包重新安装时，先将独立数据包和校验清单放在 dist，核对清单来自可信的交付副本。以下 PowerShell 命令适用于全新目录。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.lock
& $py manage.py migrate --noinput
$sum = ((Get-Content dist/SHA256SUMS.txt | Where-Object { $_.EndsWith('  market-history.jsonl.gz') }) -split ' ')[0]
& $py manage.py history_pack restore dist/market-history.jsonl.gz --sha256 $sum
.\Start.cmd
```

本次数据包应有 8 个数据集、1,059,797 根 K 线和 40,087 条其他观测。整包恢复遇摘要、行数或数据源冲突会回滚。导出命令为 `manage.py history_pack export <新文件.jsonl.gz>`，仅导出登记在 Dataset 的研究数据。请勿用它代替系统备份。

原始采集凭证继续保存在旧目录。如需在新系统封存某个旧批次，先导入对应数据集，再用虚拟环境执行 `python manage.py archive --v1 <以原始run_id命名的解包目录>`。核验结果文件、数据库、可用封条及文件清单后写入 data/archives。原始数据库和 HTTP 响应不进入交付包。

## 代码与验证

- `src/millenniumshield` 包含 Django 页面、导入和封存适配器、行情和事件服务，以及四个独立后台进程。SQLite 用于本地，生产使用 PostgreSQL。
- `src/development` 保留旧版模型、审计和研究算法。迁移范围与口径见 [迁移说明](docs/migration.md)。[旧版审计记录](docs/audits/) 中的路径与结论仅对应旧版。
- 执行 `.\.venv\Scripts\python.exe scripts/regression.py` 检查模型迁移、平台与旧版核心回归。使用本地开发环境或专用测试数据库。
- 执行 `.\.venv\Scripts\python.exe scripts/build_release.py` 重新打包。dist 中已存在的 market-history.jsonl.gz 会一并生成摘要，数据与程序仍独立存放。
- [Linux 部署、签名、启用、备份和回退](deploy/README.md)。生产环境需要单独配置，首次打包未签名，不能启动真实采集。
