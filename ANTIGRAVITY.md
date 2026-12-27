# MillenniumShield · Antigravity 开发交接

**当前进度**　新平台已经可以在本机运行，交接副本通过 267 项离线测试（64 项平台测试 + 203 项旧算法回归）。最近完成研究中心小数张回测、第一期「风险驾驶舱」UI 升级，以及可选的云端 3 档 Bark 急涨急跌警报模块（`bark` worker 与 Podman `bark` profile，默认关闭、零凭据入库）。VPS 实际版本、持续采集和通知真实投递仍待核实。

## 直接交给 Antigravity 的开场提示

> 请在当前 MillenniumShield 目录接手开发，先读 ANTIGRAVITY.md、README.md、docs/migration.md 和 deploy/podman/README.md。核对源码与现有测试，在独立本地环境跑回归，报告当前可复现的结果、待验证项和建议顺序。优先确认研究中心每格 0.125 张的任务能正常回测，以及旧版校时告警升级后不会复发。先不改业务逻辑，不连接 VPS、OKX 或 Telegram。后续按我的具体任务继续开发，使用中文沟通。

## 1. 打开正确的工程

打开解压后包含 `manage.py` 的 **MillenniumShield** 目录。这里已经是可编辑的完整源码，`dist/` 是随附的交付快照。建议在独立目录工作，避免在原工程和副本同时修改同一功能。

| 入口 | 内容 |
| --- | --- |
| [README.md](README.md) | 本机预览、管理员入口、数据导入 |
| [docs/migration.md](docs/migration.md) | 新旧模块映射、研究假设与验证范围 |
| [deploy/podman/README.md](deploy/podman/README.md) | Linux、Podman Compose、代理、升级、启停与排错 |
| [deploy/README.md](deploy/README.md) | Linux 原生部署与发布密钥管理 |
| [dist/](dist/) | 两份原始签名 ZIP、独立历史行情与 SHA-256 清单 |
| [tests/](tests/) | 新平台测试。旧算法测试位于 src/development |

旧工程 MillenniumShield_Unified 保留作历史来源。新平台独立运行。旧审计报告只描述当时的研究，旧版连续运行天数不能当作本次部署的验收结果。

## 2. 在 Windows 用空目录复现

以下命令在本交接副本根目录运行。建议使用 Python 3.13 和 PowerShell，首次安装依赖需要可用的包源。交接包没有预装虚拟环境或本地数据库。

```powershell
python -m venv .venv
$py = '.\.venv\Scripts\python.exe'
& $py -m pip install -r requirements.lock
$env:PGDATABASE = ''
$env:MS_PRODUCTION = '0'
$env:MS_DATA = Join-Path $PWD 'data'
$env:MS_PUBLIC_OKX = '0'
$env:MS_TELEGRAM_ENABLED = '0'
& $py manage.py migrate --noinput
& $py manage.py collectstatic --noinput
& $py scripts/regression.py
```

首次查看历史行情时，在空库中执行一次导入。运行测试无需导入历史库。

```powershell
$sum = ((Get-Content dist/SHA256SUMS.txt | Where-Object { $_.EndsWith('  market-history.jsonl.gz') }) -split ' ')[0]
& $py manage.py history_pack restore dist/market-history.jsonl.gz --sha256 $sum
.\Start.cmd
```

- 只读预览使用 [127.0.0.1:8797](http://127.0.0.1:8797/)。要提交回测，另运行 `.\Admin.cmd`，进入 [127.0.0.1:8798](http://127.0.0.1:8798/)。首次使用由本人在私人终端设置 owner 密码和 TOTP。管理员窗口同时运行研究进程。
- 两个本机启动器都会禁用外部采集和机器人。容器的 `.env` 通过 Compose 加载，本机运行 Django 命令时使用当前进程环境。
- 数据包核对结果为 8 个数据集、1,059,797 根 K 线、40,087 条其他观测。它只包含登记过的研究数据，不包含账户、原始响应、生产任务或通知记录。重复恢复到同名数据集会被拒绝。

## 3. 代码导航与近期改动

路径从 `src/millenniumshield/` 开始，除表中另有说明。

| 关注点 | 入口与当前行为 |
| --- | --- |
| Web 和登录 | `settings.py`、`web/urls.py`、`web/views.py`、`web/origins.py`、根目录 `static/forms.js`。单管理员、密码与动态码、表单提交前刷新 CSRF 令牌。 |
| 研究中心 | `web/templates/tools.html` → `web/views.py::jobs` → `workers/research.py::evaluate` → `domain/grid.py::replay`。每格张数大于 0、上限 100000、最多 10 位小数。按十进制字符串入库，计算使用 Decimal。0.125 张按 50% 单次成交上限模拟为 0.0625 张。该规则仅用于研究回测，风控中心仍使用原合约快照。 |
| 采集 | `web/management/commands/worker.py`、`workers/collector.py`、`adapters/storage.py`。只读 OKX 公开 BTC/ETH 数据，滚动 24 小时请求上限 12,500。无交易账户接口。 |
| 告警和通知 | `services/events.py`、`workers/monitor.py`、`workers/telegram.py`、`workers/bark.py`。原因改变时结束旧事件，过期通知不再投递；可选 `bark` profile 提供 15 秒只读 OKX 盘口三档急涨急跌/基差偏离 Bark 推送（默认关闭）。 |
| 迁移与存储 | `web/models.py`、`web/migrations/`、`adapters/importer.py`、`web/management/commands/history_pack.py`。本地 SQLite，生产 PostgreSQL。原始凭证、封存与归一化研究数据分开存放。 |
| 算法与文献 | 根目录 `src/development/` 保存旧算法和测试，`knowledge_base/` 保存研究文献。回测与前瞻实测分开解释。 |

## 4. 交接时的验证结论

**本次在交接副本复核**　使用原工程已有的 Python 3.13 虚拟环境和隔离数据目录执行 `scripts/regression.py`，53 项平台测试与 203 项旧算法测试全部通过。Django 检查无异常，未发现未生成的迁移。未生成 public 时 WhiteNoise 可能提示目录缺失，执行上面的 collectstatic 即可。副本签名与原发布清单一致。

**之前的本地联调**　曾用 Nginx Stream TLS 解密和 Chromium 验证登录、设置保存和任务提交。浏览器提交 0.125 张后已核对数据库和历史记录，两条回测路径均有成交。代理测试工具、浏览器缓存和临时账号不随包交付。

**建议优先复核**　在本机先跑以下测试。线上事项需要用户另行授权。

```powershell
& $py manage.py test tests.test_platform.ShieldTests.test_fractional_grid_job tests.test_platform.ShieldTests.test_grid_half_fill_is_fractional tests.test_collection_alerts tests.test_proxy tests.test_release --noinput
```

1. 确认当前 VPS 上的 web、collector、monitor 和 telegram 使用同一版本，迁移 `0002_retire_host_clock_alerts` 已执行。若仍显示旧版校时要求，检查是否有旧进程写入同一数据库。主机校时文件和专用校时服务已退役。
2. 核实采集容器预检、最新心跳、请求计数与持久化，再观察跨 UTC 日封存和连续七天运行。预检通过本身无法证明行情已入库。
3. 获得本人明确授权后再验证 Telegram 私聊查询、实际投递、故障恢复和重复通知。不要将完整 .env、验证码、Cookie 或私钥写入交接记录。

## 5. 生产配置与发布约定

- 目标为个人 Linux VPS。实际链路为浏览器 HTTPS → Nginx Proxy Manager Stream 终止 TLS → Web 内网 HTTP 8780。MS_CSRF_ORIGIN 填用户自己的浏览器完整来源，含非默认端口，不带路径。配置 HTTPS 后启用 Secure Cookie。实际域名未随包提供。
- Alpine 镜像由 web 构建，各应用服务复用。Compose 顶层只有 services，各服务通过 env_file 引用 .env。容器部署新装或升级先按手册运行 `python3 scripts/init_compose.py`，自动补齐空缺公钥并保留已有凭据。公钥不匹配时先核实发布身份。
- 采集默认关闭。生产模式、MS_PUBLIC_OKX=1 和 live 配置共同启用采集进程。每次启动时自动申请采集，仍检查磁盘与签名。网页停止只对本次进程有效，长期停用需设置 MS_PUBLIC_OKX=0 并重新创建对应容器。
- 生产数据和凭据不随交接包交付。升级保留原 .env 与 .podman/，同一 UTC 日的采集批次绑定同一版本。真实部署前先备份并核对发布摘要。
- 改动 src、static、knowledge_base、manage.py 或 requirements.lock 后需要重新签名。原 Windows 打包账户使用 `.\.venv\Scripts\python.exe scripts/build_release.py`。签名私钥由本机 DPAPI 保护，仅原打包环境持有。其他开发环境可执行测试和修改源码，正式发布回到可信打包机。随附 release.pub 和 release.sig 可验证本次快照。

## 6. 包的边界

本副本来自签名 Linux 源码 ZIP。另附签名 Podman 部署包、原源码 ZIP、历史行情和摘要。没有复制真实 .env、签名私钥、已登录会话、SQLite 数据库、.podman、调试日志、缓存、虚拟环境或旧工程原始凭证。请将本目录视为独立开发副本，修改后自行纳入版本管理。
