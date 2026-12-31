# 千禧年之盾 · Podman 容器部署

**已有部署升级**请直接查看[升级流程](deploy/podman/README.md#podman-upgrade)。保留原 `.env`、`.podman/` 和定制 `compose.yaml`。先在临时目录剔除通用配置，禁止直接解压覆盖部署目录。以下初始化命令仅用于新装。

在 Linux 主机的空目录解压 MillenniumShield-podman.zip。准备 Python 3.10+、Podman 和 podman-compose。首次构建需要联网下载基础镜像、Alpine 软件包和 Python 依赖。请先通过可信渠道核对 ZIP 的 SHA-256 摘要。

在解压后的项目根目录执行以下命令。

```bash
python3 scripts/init_compose.py
podman-compose config -q
podman-compose up -d --build
podman-compose ps
```

首次运行时，初始化脚本使用带中文注释的 `.env.example` 生成私有 `.env` 和随机密码。请勿提前复制空白模板覆盖已有配置。所有已启动的服务共享 `.env`。请仅在私人终端操作。

Web 服务健康检查通过后，执行 `podman-compose exec web python manage.py owner` 创建管理员并绑定验证器。通过本机 http://127.0.0.1:8780/ 登录。

Nginx Proxy Manager 的 Stream 若已配置证书，请在 `.env` 设置 `MS_CSRF_ORIGIN=https://shield.example.com:18443`，替换为浏览器实际域名和外部端口。重建 Web 后通过 HTTPS 登录。该模式启用 Secure Cookie，代理仍通过内网 HTTP 连接 Web 的 8780 端口。纯 HTTP 透传通常可留空。

发布签名已随包提供。新装时运行一次 `python3 scripts/init_compose.py`，会自动配置空缺的发布公钥并保留现有凭据。无需在服务器签名或挂载验证目录。

默认关闭真实行情采集、Telegram 和 Bark 急警报。在 .env 设置 `MS_PRODUCTION=1`、`MS_PUBLIC_OKX=1` 和 `COMPOSE_PROFILES=live` 后，采集进程将在启动时自动预检并采集，无需网页确认。启用 Telegram / Bark 时可合并设为 `COMPOSE_PROFILES=live,telegram,bark`（其中 Bark 只需再填 `MS_BARK_ENABLED=1` 和你的 `MS_BARK_URL` 即可 7×24 云端推三档急涨急跌与基差警报）。如需长期停用采集，请将 MS_PUBLIC_OKX 调回 0 并重建 web 和 collector。

修改后执行 `podman-compose up -d --build --force-recreate` 载入配置。升级已有采集实例前，先参阅部署手册的批次与停机说明。

历史数据可单独导入。已有部署升级前，请保留原来的 `.env` 和持久化目录并做好备份。请按 [容器部署手册第 3 节](deploy/podman/README.md) 配置 Nginx stream 透传 HTTP，只在可信内网发布端口。
