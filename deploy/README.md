# Linux 单机部署操作手册

本包为源码和锁定依赖清单，部署时需要可用的 Python 包源。以下步骤留给将来的目标主机。目前未连接 VPS、申请证书或发送消息。先在隔离环境演练恢复与回滚，真实采集和消息投递分别启用。

## 1. 准备主机与构建

需要支持 systemd 的 Linux、Python 3.13（含 venv 和 pip）、PostgreSQL 服务及匹配的客户端、Caddy、chrony。以下示例假设本机 PostgreSQL 通过 Unix 套接字和同名系统账号进行 peer 认证，使用新的专用数据库。服务器防火墙只对外开放必要的管理入口和 Web 的 80、443，应用绑定回环 8780。准备独立域名，核对 DNS 指向后再启用 HTTPS。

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

用 `sudoedit /etc/millenniumshield/shield.env` 填写 MS_DOMAIN（仅域名）与独立的 MS_SECRET（至少 50 字符，可在私人终端用 `openssl rand -hex 48` 生成）。保持 MS_PRODUCTION=1，初次设置 MS_PUBLIC_OKX=0、MS_TELEGRAM_ENABLED=0。模板使用 /var/run/postgresql。保护环境文件为 root 所有、权限 0600，不把密钥写入程序、聊天或版本库。

以下示例假定数据包已放在 shield 可读的 /srv/shield-import 下。首次部署只执行一次 owner 和 restore。替换数据包时请改用对应可信清单中的 SHA-256。

```bash
cd /opt/millenniumshield/current
sudo bash deploy/manage.sh migrate --noinput
sudo bash deploy/manage.sh owner
sudo bash deploy/manage.sh history_pack restore /srv/shield-import/market-history.jsonl.gz --sha256 bf7c81e3946d4a37d254f3bab3a098cbbe6f5be8f7e94d37d7dfe8188adb2063
sudo bash deploy/manage.sh check --deploy
sudo systemctl enable --now shield@web shield@research
```

owner 会在当前终端要求密码、展示 TOTP 二维码并验证动态码，随后仅显示一次恢复码。网页没有公开注册。上线前检查所有部署告警。本版本 HSTS 为一天，未对全部子域强制启用，也未申请 preload。因此预期会有 security.W005 和 security.W021。评估域名及其他子域后再决定是否扩大范围。

将 deploy/Caddyfile 的站点段合并进现有 Caddy 配置，把 `{$MS_DOMAIN}` 替换成实际域名，或在 **Caddy 服务自身** 设置同名环境变量。保留其他站点。执行 `sudo caddy validate --config /etc/caddy/Caddyfile` 后再重新加载 Caddy。验证未认证访问被重定向至登录页，登录后静态文件、研究提交、退出和安全 Cookie 正常。研究进程只经本机 Unix 套接字访问 PostgreSQL。

## 3. 有明确授权后再启用外部服务

**采集**。本次交付为未签名构建。准备启用真实采集时，在受控的离线构建机上使用项目 venv 运行以下命令。首次签名会在指定的工程外路径生成加密私钥，需设置至少 16 字符的密码。保存私钥和密码，只有公钥交给运行主机。

```bash
python scripts/sign_release.py /private/offline/shield.pem
python scripts/build_release.py
```

把新的签名构建作为新版本重新部署。签名覆盖 src、static、knowledge_base、manage.py 和 requirements.lock。还需单独核对整个包的可信摘要。将 MS_RELEASE_PUBLIC 设置为签名脚本输出的公钥值，MS_PUBLIC_OKX=1。确保 timedatectl 显示时钟同步、chronyc tracking 状态正常且偏差不超过 250 毫秒，存储空间充足。每个 UTC 日使用同一份构建，换版安排在新批次开始前。

```bash
sudo systemctl restart shield@web
sudo systemctl enable --now shield@collector shield@monitor
sudo systemctl status shield@collector shield@monitor
```

在网页系统管理中用密码和新动态码确认启动。检查心跳、数据新鲜度、失败原因和请求计数。仅访问 OKX 公开 BTC、ETH 行情，滚动 24 小时最多预留 12,500 个请求。跨 UTC 日核验封存，保留清单和响应摘要。若有未完成预留、缺件、签名失败或摘要不符，先停止采集并保留原件核查。不要补造凭证。用 `sudo bash deploy/manage.sh quality` 检查近期六轨诊断。连续运行、故障恢复和七日可用性需要实测。

**Telegram**。使用专用机器人，先由本人在私人对话中启动会话。长轮询要求该机器人没有其他轮询器和生效中的 webhook。用 sudoedit 在 /etc/millenniumshield/telegram.env 设置 MS_BOT_TOKEN 和正整数 MS_CHAT_ID。该文件只加载到 telegram 实例。在 shield.env 设置 MS_TELEGRAM_ENABLED=1，核准通知等级和待发送队列后执行 `sudo systemctl enable --now shield@telegram`。改配置后重启相应实例。未授权时保持停用。

支持 `/status`、`/price BTC`、`/risk ETH`、`/prob ETH 1800 24h`、`/alert`、`/report`。只处理指定本人私聊的查询，群聊和其他用户不能控制系统。日报使用北京时间。实时数据过期会暂停实时分析。投递结果未知时保留记录，核查后处理。手动停用外发可执行 `sudo systemctl disable --now shield@telegram` 并将对应开关复原。

## 4. 维护与回滚

- 用 `journalctl -u shield@collector -n 100` 等查看状态。服务失败时会限频重启，持续失败需人工核查。监控 PostgreSQL 占用、/var/lib/millenniumshield/receipts 和 archives 的磁盘余量。当前不自动清除历史归档。需要时用 `sudo bash deploy/manage.sh archive --day YYYY-MM-DD` 重验已结束的 UTC 日批次。
- 备份前在系统管理停止采集，确认在途请求完成，再停止 web、research、collector、monitor、telegram 所有已运行实例。从 current 执行 `sudo -u shield bash deploy/backup.sh /srv/shield-backups/新目录名`。父目录需预先允许 shield 写入。备份包含数据库、数据目录、版本路径和摘要。另行加密保管环境配置与对应程序包，限制访问，定期演练异机恢复。
- 恢复演练先在独立空目录下核对 `sha256sum -c SHA256SUMS`，以 shield 身份用 `pg_restore --exit-on-error --no-owner -d 新建空库 db.dump` 恢复，并解压 receipts.tar.gz 到全新的数据目录。切换演练配置，关闭外部开关，核对账户、批次、封存和页面。pg_restore --list 只检查目录，不能取代真实恢复。
- 回滚前确认旧版与当前数据库兼容。停止服务后执行 `sudo bash deploy/switch.sh /opt/millenniumshield/releases/旧版本`，必要时恢复配套数据库、配置、数据和单元文件。重新执行部署检查，先启动 Web 和研究进程。确认签名、采集意图与投递队列后再恢复其余角色。

参考 [Django 部署清单](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)、[Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https)、[Telegram Bot API](https://core.telegram.org/bots/api)、[PostgreSQL 备份](https://www.postgresql.org/docs/current/app-pgdump.html)。
