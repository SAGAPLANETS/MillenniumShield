# Linux 单机部署操作手册

本包为源码和锁定依赖清单，部署时需要可用的 Python 包源。先在隔离环境演练恢复与回滚，真实采集和消息投递分别启用。

## 1. 准备主机与构建

需要支持 systemd 的 Linux、Python 3.13（含 venv 和 pip）、PostgreSQL 服务及匹配的客户端。以下示例假设本机 PostgreSQL 通过 Unix 套接字和同名系统账号进行 peer 认证，使用新的专用数据库。应用默认绑定回环地址 127.0.0.1:8780。仅在可信内网使用 HTTP，防火墙禁止公网访问 Web。

在独立的构建账号下，将程序 ZIP、历史 .gz、来自可信渠道的 SHA256SUMS.txt 存到同一目录。首次部署使用以下命令，每次更新使用新版本目录，避免覆盖已有版本。

```bash
set -e
sha256sum -c SHA256SUMS.txt
sudo useradd --system --user-group --home-dir /var/lib/millenniumshield --shell /usr/sbin/nologin shield
sudo -u postgres createuser --no-superuser --no-createdb --no-createrole shield
sudo -u postgres createdb -O shield millenniumshield
release=/opt/millenniumshield/releases/local-001
sudo install -d -m 0755 /opt/millenniumshield/releases
sudo mkdir "$release"
sudo chown "$(id -un):$(id -gn)" "$release"
python3.13 -m zipfile -e MillenniumShield-linux.zip "$release"
cd "$release"
bash deploy/prepare.sh
sudo bash deploy/switch.sh "$release"
sudo bash deploy/service-config.sh
```

prepare 在最终路径创建 venv、检查依赖、收集静态资源并执行离线回归。switch 要求所有 shield 实例已停止。service-config 写入模板单元和两个服务覆盖文件，保留已有的环境配置。生产账号只需读取程序目录，持久化目录为 /var/lib/millenniumshield。保持虚拟环境路径不变。

## 2. 管理员和历史数据

用 `sudoedit /etc/millenniumshield/shield.env` 填写独立的 MS_SECRET（至少 50 字符，可在私人终端用 `openssl rand -hex 48` 生成）。保持 MS_PRODUCTION=1，初次设置 MS_PUBLIC_OKX=0、MS_TELEGRAM_ENABLED=0。模板使用 /var/run/postgresql。保护环境文件为 root 所有、权限 0600，不把密钥写入程序、聊天或版本库。

以下示例假定数据包已放在 shield 可读的 /srv/shield-import 下。首次部署只执行一次 owner 和 restore。替换数据包时请改用对应可信清单中的 SHA-256。

```bash
cd /opt/millenniumshield/current
sudo bash deploy/manage.sh migrate --noinput
sudo bash deploy/manage.sh owner
sudo bash deploy/manage.sh history_pack restore /srv/shield-import/market-history.jsonl.gz --sha256 bf7c81e3946d4a37d254f3bab3a098cbbe6f5be8f7e94d37d7dfe8188adb2063
sudo bash deploy/manage.sh check --deploy
sudo systemctl enable --now shield@web shield@research
```

owner 会在当前终端要求密码、展示 TOTP 二维码并验证动态码，随后仅显示一次恢复码。网页没有公开注册。检查部署告警，确认访问范围仅限可信内网。

使用本机 Nginx stream 时，可执行 `python3 scripts/render_nginx.py --upstream 127.0.0.1:8780`，将输出放入 Nginx 的 stream 块。将 listen 绑定到实际内网 IP，限制来源后再加载配置。验证登录、动态码、静态文件和退出操作。

## 3. 有明确授权后再启用外部服务

**采集**。正式打包命令自动完成签名和包内验签。首装前请通过可信渠道核对整个 ZIP 的 SHA-256，签名覆盖 src、static、knowledge_base、manage.py 和 requirements.lock。Linux 原生部署的 deploy/shield.env.example 已带公钥。原生升级时应与已有 MS_RELEASE_PUBLIC 核对，确认版本和来源后设置 MS_PUBLIC_OKX=1。Podman 部署由 `scripts/init_compose.py` 自动配置公钥，详见 [容器手册](podman/README.md)。

在受控的 Windows 打包机上用项目 venv 执行 `python scripts/build_release.py`。首次运行时在 `%LOCALAPPDATA%\MillenniumShield\Signing\release-ed25519.dpapi` 创建当前 Windows 用户保护的签名密钥。以后用同一台机器和同一账户打包。私钥不会进入 ZIP。请妥善保管账户和密钥，单独复制 DPAPI 文件不能保证换机后可用。

在其他受控打包机上可使用 `python scripts/build_release.py --signing-key /private/offline/shield.pem` 指定工程外的加密 Ed25519 PEM。指定新路径且尚未绑定发布身份时，会提示设置至少 16 字符口令并生成密钥。已有 release.pub 与打包密钥不匹配时停止发布。不要将私钥或口令传到部署主机。

确保磁盘可用空间至少为 1 GiB。每个 UTC 日使用同一份构建，换版安排在新批次开始前。

```bash
sudo systemctl restart shield@web
sudo systemctl enable --now shield@collector shield@monitor
sudo systemctl status shield@collector shield@monitor
```

生产模式下采集进程启动时会应用 MS_PUBLIC_OKX。设为 1 时自动申请采集，网页停止只持续到进程重启。长期停用请设为 0 并重启采集进程和 Web。检查心跳、数据新鲜度、失败原因和请求计数。仅访问 OKX 公开 BTC、ETH 行情，滚动 24 小时最多预留 12,500 个请求。跨 UTC 日核验封存，保留清单和响应摘要。若有未完成预留、缺件、签名失败或摘要不符，先停止采集并保留原件核查。不要补造凭证。用 `sudo bash deploy/manage.sh quality` 检查近期六轨诊断。连续运行、故障恢复和七日可用性需要实测。

**Telegram**。使用专用机器人，先由本人在私人对话中启动会话。长轮询要求该机器人没有其他轮询器和生效中的 webhook。用 sudoedit 在 /etc/millenniumshield/telegram.env 设置 MS_BOT_TOKEN 和正整数 MS_CHAT_ID。该文件只加载到 telegram 实例。在 shield.env 设置 MS_TELEGRAM_ENABLED=1，核准通知等级和待发送队列后执行 `sudo systemctl enable --now shield@telegram`。改配置后重启相应实例。未授权时保持停用。

支持 `/status`、`/price BTC`、`/risk ETH`、`/prob ETH 1800 24h`、`/alert`、`/report`。只处理指定本人私聊的查询，群聊和其他用户不能控制系统。日报使用北京时间。实时数据过期会暂停实时分析。投递结果未知时保留记录，核查后处理。手动停用外发可执行 `sudo systemctl disable --now shield@telegram` 并将对应开关复原。

## 4. 维护与回滚

- 用 `journalctl -u shield@collector -n 100` 等查看状态。服务失败时会限频重启，持续失败需人工核查。监控 PostgreSQL 占用、/var/lib/millenniumshield/receipts 和 archives 的磁盘余量。当前不自动清除历史归档。需要时用 `sudo bash deploy/manage.sh archive --day YYYY-MM-DD` 重验已结束的 UTC 日批次。
- 备份前在系统管理停止采集，确认在途请求完成，再停止 web、research、collector、monitor、telegram 所有已运行实例。从 current 执行 `sudo -u shield bash deploy/backup.sh /srv/shield-backups/新目录名`。父目录需预先允许 shield 写入。备份包含数据库、数据目录、版本路径和摘要。另行加密保管环境配置与对应程序包，限制访问，定期演练异机恢复。
- 恢复演练先在独立空目录下核对 `sha256sum -c SHA256SUMS`，以 shield 身份用 `pg_restore --exit-on-error --no-owner -d 新建空库 db.dump` 恢复，并解压 receipts.tar.gz 到全新的数据目录。切换演练配置，关闭外部开关，核对账户、批次、封存和页面。pg_restore --list 只检查目录，不能取代真实恢复。
- 回滚前确认旧版与当前数据库兼容。停止服务后执行 `sudo bash deploy/switch.sh /opt/millenniumshield/releases/旧版本`，必要时恢复配套数据库、配置、数据和单元文件。重新执行部署检查，先启动 Web 和研究进程。确认签名、采集意图与投递队列后再恢复其余角色。

参考 [Django 部署清单](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)、[Telegram Bot API](https://core.telegram.org/bots/api)、[PostgreSQL 备份](https://www.postgresql.org/docs/current/app-pgdump.html)。
