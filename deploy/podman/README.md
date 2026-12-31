# Podman Compose 单机部署

统一使用根目录的 [compose.yaml](../../compose.yaml)。配置集中在项目根目录的 .env。若旧版已经运行，请先阅读第 4 节的数据迁移说明。如复用原目录，请将旧的 podman-compose.yml 移出项目，避免自动合并两份配置。脚本中的 `-f podman-compose.yml` 和 COMPOSE_FILE 也应改为指向 compose.yaml。

从解压后的项目根目录执行。使用 Linux、Python 3.10+、支持容器 DNS 的 Podman 和 podman-compose 1.6 系列。以下按普通用户运行 Podman 编写。不要同时启动占用相同端口的原生服务。

应用从 docker.io/library/alpine:latest 构建。镜像内使用 /opt/venv，构建阶段安装 requirements.lock 并收集静态文件。运行进程使用 UID 10001。数据库独立使用 docker.io/library/postgres:17-alpine。切换 PostgreSQL 大版本前须迁移数据库。Alpine 的 latest 标签会更新，生产发布请记录实际镜像 ID 并保留上一版本。

## 1. 首次构建和登录

```bash
python3 scripts/init_compose.py
podman-compose config -q
podman-compose build web
podman-compose up -d
podman-compose ps
podman-compose exec web python manage.py owner
```

初始化脚本在本机生成 .env 和 .podman 子目录。重复运行保留已有设置并补齐缺项。首次安装或旧配置中公钥为空时，脚本自动写入 release.pub 中的发布公钥。若 .env 已绑定不同公钥，脚本会停止并保持原文件不变。六个服务统一使用 `env_file: .env`。所有启动的容器都能读取该文件中的全部配置，包括数据库管理员密码、应用密钥和已填写的 Telegram 令牌。请妥善保管 .env，不要复制给其他人或打印含凭据的完整 config。使用来自 ZIP 的副本时，确保 deploy/podman/init.sql 对数据库容器可读，必要时执行 `chmod 644 deploy/podman/init.sql`。

仅在私人终端初始化一次管理员。设置至少 12 字符的密码，扫描 TOTP 二维码并离线保存恢复码。在运行容器的电脑打开 http://127.0.0.1:8780/ 登录。默认仍需要管理员身份。更改回环端口可编辑 .env 中的 MS_WEB_PORT。

| 服务 | 默认状态 | 功能 |
| --- | --- | --- |
| db | 启动 | PostgreSQL，无宿主机映射端口。空目录首次启动创建普通账号 shield。 |
| web | 启动 | 自动执行数据库迁移，提供 Gunicorn 和静态资源。 |
| research、monitor | 启动 | 等待 Web 健康检查通过。 |
| collector | 可选 live | 只读公开行情。环境开关开启时自动申请采集，通过发布验签后开始请求。 |
| telegram | 可选 telegram | 私聊指令与通知。 |
| bark | 可选 bark | 15 秒轮询 OKX 公开盘口，三档急涨急跌与基差偏离 Bark 推送（默认关闭）。 |

所有服务使用 Compose 默认网络，只有 Web 映射到宿主机。所有应用服务复用 web 构建的本地镜像。首次启动时查看 `podman-compose logs db web`，确认迁移已完成。数据库密码只在空目录初始化时写入数据库，单独修改 .env 不会更新现有数据库密码。

## 2. 载入历史数据

首次使用空的 PostgreSQL 数据目录时可从独立数据包恢复。容器不会读取 Windows 的 data 或 .venv。将 market-history.jsonl.gz 和含有该文件摘要的可信 SHA256SUMS.txt 放在项目根目录下的 dist 文件夹，再运行以下命令。

```bash
(cd dist && awk '$2=="market-history.jsonl.gz"' SHA256SUMS.txt | sha256sum -c -) || exit 1
install -m 0644 dist/market-history.jsonl.gz .podman/import/
digest=$(awk '$2=="market-history.jsonl.gz" {print $1}' dist/SHA256SUMS.txt)
podman-compose exec -T web python manage.py history_pack restore /import/market-history.jsonl.gz --sha256 "$digest"
```

应用只读挂载 .podman/import。恢复完成后在系统管理核对 8 个数据集。重复恢复同名批次会被拒绝。

## 3. 代理入口、内网 HTTP 和可选进程

### Nginx Proxy Manager 的 Stream 已配置证书

如果浏览器走 HTTPS，Nginx Proxy Manager 在 TCP 入口解密，后续通过容器网络使用 HTTP 连接 Web，按以下步骤配置。已有 Stream 无需再添加下文的明文监听。

1. 保留 Stream 原有的 TCP 监听和证书，转发到共享网络中可达的 Web 主机，容器端口为 8780。证书保留在代理端，后端无需证书或重定向。不要将明文后端开放到公网。
2. 在项目的 `.env` 中设置唯一的 `MS_CSRF_ORIGIN`。例如浏览器打开 `https://shield.example.com:18443/login/`，使用以下值。请替换为自己的入口，使用浏览器看到的外部端口，默认 443 可以省略。

```dotenv
MS_CSRF_ORIGIN=https://shield.example.com:18443
```

3. 更新代码后重建 Web。保留原有 `.env`、`.podman/` 和定制 `compose.yaml`。已使用采集服务时，请按下方升级流程同步更新其他服务。

```bash
podman-compose build web
podman-compose up -d --no-deps --force-recreate web
```

4. 从同一 HTTPS 入口重新打开 `/login/`。如果 Web 容器地址发生变化，请确认 Stream 指向当前地址，并在需要时重新加载代理。HTTPS 配置会为会话和 CSRF Cookie 启用 Secure，普通 HTTP 内网地址将无法使用这些 Cookie 登录。容器内的 HTTP 健康检查不受影响。

此时后端看到的协议为 HTTP，浏览器 Origin 为 HTTPS。应用只额外信任配置的精确来源，仍然校验 CSRF 令牌。无需在 Stream 中注入 HTTP 请求头。若要恢复纯 HTTP 访问，清空该值并重新创建 Web 容器。

### Nginx stream 透传

Web 始终使用明文 HTTP，接受浏览器原始的合法 Host 和端口。生产实例可以继续用 `MS_PRODUCTION=1`，此时要求 PostgreSQL 和强密钥。已有部署可沿用原 .env 中的数据库、密钥和挂载配置。

登录仍需密码、动态验证码和 CSRF 校验。客户端提供的代理头不参与登录限流，经过同一代理的请求共享限流计数。明文 HTTP 不加密密码和会话，只允许可信内网或 VPN 访问。可用内网 IP 或指向入口的域名加端口打开页面。

1. 在项目目录构建并更新应用。下面的命令会重建已启用的服务，安排好停机窗口。已在采集的实例请先按下方升级流程停止旧版采集。

```bash
podman-compose build web
podman-compose up -d --force-recreate
podman-compose ps
```

2. 让现有 Nginx 容器和 Web 共享能解析 `web` 的容器网络。把 [nginx-stream.conf](nginx-stream.conf) 的内容放进 nginx.conf 顶层的 `stream { }` 内。已有 stream 块只需增加一个 server。若上游服务名不同，可用 `python3 scripts/render_nginx.py --upstream 其他服务名:8780` 生成片段。这里的上游地址不加 http://，不启用 PROXY protocol。

```nginx
stream {
    include /etc/nginx/stream.d/nginx-stream.conf;
}
```

   上例假设已将项目的 deploy/podman/nginx-stream.conf 挂载到 Nginx 容器内对应路径。配置只允许回环地址、IPv4 私网和 IPv6 本地唯一路由地址。使用其他 VPN 网段时，请在 `deny all` 前添加对应的 `allow`。容器转发可能隐藏真实来源地址，仍应限制宿主机的监听地址和防火墙。

3. 在 **Nginx 容器** 的端口映射中发布 TCP 18780，仅绑定宿主机内网 IP，例如 `192.168.1.10:18780:18780/tcp`。更改端口映射需要重建 Nginx 容器。Web 的 MS_WEB_BIND 可保持 127.0.0.1。已映射其他内网端口时可直接沿用，并调整 listen。限制防火墙来源，避免公网访问。
4. 在 Nginx 容器内运行 `nginx -t && nginx -s reload`。若出现 unknown directive "stream"，需安装或加载 Nginx stream 模块。用浏览器打开 `http://192.168.1.10:18780/login/`，替换为实际 IP。预期登录页返回 200，登录后可打开仪表盘。Web 容器重建后如 IP 变化，应重新加载 Nginx 以刷新上游地址。

**入口端口与上游端口**。Nginx 可以监听 8080，Web 容器内的 Gunicorn 固定监听 TCP 8780。直连 Web 容器时，填 `proxy_pass web:8780;` 或当前容器 IPv4 加 `:8780`。MS_WEB_PORT 只控制宿主机映射。若已存在 8080 的 server 块，请修改原来的上游，不要重复添加监听。若使用命名 upstream，则修改对应 upstream 中的 server 地址。

在项目根目录用 `python3 scripts/render_nginx.py --listen-port 8080 --upstream web:8780` 可生成完整片段。通过 `--allow` 可增加可信来源 IP 或 VPN 网段。明文服务请走内网、VPN 或 SSH 隧道。IP 白名单不能加密连接。

如浏览器提示 ERR_EMPTY_RESPONSE，检查 Nginx 容器错误日志。`connect() failed ... Connection refused` 表示连接上游被拒绝，先核对日志中 upstream 的地址和端口。`access forbidden by rule` 表示来源未通过访问控制。请在 Nginx 容器内验证 `curl -i http://web:8780/login/` 返回 200。若服务名同时解析到两种地址，先用实际可达的 IPv4 验证。Nginx 变更只需检查并重载代理，Web 不需要重建。

### 域名加自定义端口

例如浏览器访问 `http://shield.lan:18082/login/`，宿主机将 18082 映射到 Nginx 容器的 18780，stream 再连接 `web:8780`。纯 TCP 透传时，浏览器的 Origin 和应用识别的地址都应为 `http://shield.lan:18082`。此时 `MS_CSRF_ORIGIN` 留空即可。

出现 `403 · CSRF / origin` 时，比较错误页上的两行地址。若后端 Host 缺少外部端口或变成内部主机，检查链路里是否另有 HTTP 代理。在该代理的 HTTP location 中可用 `proxy_set_header Host $http_host;` 保留原始 Host。stream 块不支持这条指令。

若无法调整中间层，可在已有的 `.env` 设置一个由你控制的可信入口。下面的域名和端口要替换为浏览器地址栏的实际值，只填协议、主机和外部端口，不带登录路径。不要填写通配符、容器地址或不认识的来源。

```dotenv
MS_CSRF_ORIGIN=http://shield.lan:18082
```

首次升级请按上文命令重建镜像和容器。之后仅改该值时运行 `podman-compose up -d --no-deps --force-recreate web` 重新载入环境变量，并在 Web 地址变化后重载 Nginx。此项仅增加一个精确的可信来源，仍会验证表单令牌和 Cookie。

若浏览器 Origin 显示 `null`，不要将它添加为可信来源。请在独立浏览器窗口直接打开服务，检查是否有隐私扩展、浏览器策略或嵌入页面隐藏来源。

### 登录和表单提交

更新本版本后，请关闭更新前的页面，从当前访问地址重新打开 `/login/` 并登录一次。会话和 CSRF Cookie 已改用本应用专属名称。SSH 本地转发到 8080 时使用 `http://127.0.0.1:8080/login/`；通过 Nginx stream 时用浏览器实际连接的内网 IP 和监听端口。打开表单和提交时保持同一入口。

提交前，浏览器通过同源 `GET /api/v1/csrf` 刷新表单令牌。系统不会自动重试已被拒绝的操作。若仍出现 403，请根据页面上的短码排查。

| 短码 | 处理方式 |
| --- | --- |
| cookie | 允许当前站点保存 Cookie，检查隐私设置或扩展是否阻止了 Cookie。 |
| stale | 重新打开表单。另一标签页登录或重新验证后，已打开表单的旧令牌可能失效。 |
| missing | 核对是否部署了完整的页面和静态资源，检查提交中是否包含 csrfmiddlewaretoken。 |
| origin | 对照错误页上的浏览器 Origin 和后端地址。外部 HTTPS、内部 HTTP 请参阅本节开头的证书配置。纯 HTTP 请参阅“域名加自定义端口”。 |

排查时只需记录短码、路径和状态码。不要分享 Cookie、密码、动态码或表单令牌。

### 可选进程

**持续采集**。采集进程每次启动时从容器环境读取开关。启用后自动预检，无需登录网页确认。旧版启用过采集许可的部署升级前应核对开关，避免重建容器时意外恢复采集。

确认要启用公开行情采集后，在 .env 中设置以下三项。已有 Telegram 服务时使用 `COMPOSE_PROFILES=live,telegram`。生产模式还需要 PostgreSQL 和至少 50 个字符的 MS_SECRET。保留现有数据库、密钥、挂载和 HTTPS 入口配置。

```dotenv
MS_PRODUCTION=1
MS_PUBLIC_OKX=1
COMPOSE_PROFILES=live
```

发布包已在打包机完成 Ed25519 签名，私钥留在打包机。首次部署前请用可信渠道核对整包 SHA-256 摘要（包括配置模板和构建脚本）。同一 ZIP 内的公钥不能单独证明下载来源。镜像构建会复制并校验 release.sig 和 release.pub，运行时仍使用 .env 固定的 MS_RELEASE_PUBLIC 验签。无需手动复制签名、挂载验证目录或修改公钥。旧的 MS_VERIFY_MOUNT 会被忽略。

若初始化提示公钥冲突，请核实部署包来源及发布者是否更换密钥，勿直接清空旧公钥。每日采集批次绑定版本，若当天已有批次，请先使用原版本完成并封存，避免同一 UTC 日混用版本。

当前版本不再读取宿主机校时记录，也不需要专用校时服务。旧 .env 中的 MS_CLOCK_PROOF 会被忽略。曾安装旧版用户服务的主机可执行 `systemctl --user disable --now shield-clock.service` 停用它。保留系统正常的时间同步，行情入库仍检查数据时间和请求期间的时钟跳变。

<a id="podman-upgrade"></a>

### Release ZIP 原地升级

先停止采集并确认旧批次已封存，备份数据库、运行目录和配置。使用原 Podman 用户进入原部署目录，始终保留 **`.env`、`.podman/` 和定制 `compose.yaml`**，包括外部网络 `shared-net`、`container_name: msweb` 和 Dockge 标签。不要直接在部署目录解压、重新初始化配置或删除卷。

下载目标版本的 Podman ZIP，按发布说明核对 SHA-256。以下命令适用于包含升级脚本的目标包。旧部署本地没有脚本时，也可从已校验的目标包临时提取脚本。脚本在临时目录解压，删除通用 `compose.yaml`，跳过私有路径，再覆盖应用文件。它不清理旧文件，也不重启服务。

```bash
(
  set -eu
  zip="$HOME/Downloads/MillenniumShield-podman.zip"
  sha="替换为目标版本公布的64位SHA256"
  printf '%s  %s\n' "$sha" "$zip" | sha256sum -c -
  tmp=$(mktemp -d)
  trap 'rm -f "$tmp/upgrade_podman.py"; rmdir "$tmp"' EXIT
  python3 -c 'import sys,zipfile; sys.stdout.buffer.write(zipfile.ZipFile(sys.argv[1]).read("scripts/upgrade_podman.py"))' "$zip" > "$tmp/upgrade_podman.py"
  python3 "$tmp/upgrade_podman.py" "$zip" "$sha"
  podman-compose config -q
)
```

仅在上述命令成功后继续。以下示例适用于数据库已运行、启用采集和 Telegram 的部署。按实际启用情况增减可选服务和对应 profile。Web 启动后先等待健康检查通过，再恢复后台服务。

```bash
podman-compose build web
podman-compose --profile live --profile telegram stop collector monitor research telegram
podman-compose --profile live up -d --force-recreate --no-deps web
podman-compose exec web python manage.py showmigrations web
podman-compose --profile live --profile telegram up -d --force-recreate --no-deps collector monitor research telegram
```

待 web 健康检查通过后再执行最后两条命令。核对迁移输出中已有 `[X] 0002_retire_host_clock_alerts`。该迁移会关闭旧版“主机校时记录不可用”等告警，让待发送的旧通知过期，保留历史消息。若此后出现“检测到旧版校时检查”，请确认连接同一数据库的旧版 collector 容器或原生采集进程已退出。无需重装校时服务。

首次部署请按第 1 节启动所有服务。可以在系统管理查看心跳、请求计数和预检状态，或运行 `podman-compose --profile live exec collector python manage.py check_collection` 单独检查许可、磁盘和签名。该命令不改变采集状态，也不请求行情。

网页中的“停止采集”对当前采集进程持续有效，重启进程会重新应用环境配置。长期停用请把 `MS_PUBLIC_OKX` 设为 `0`，保留 live 并按上面的命令重新创建 web 和 collector。确认显示“已停止”后可关闭 live。通知规则仍在网页单独保存。

**Telegram**。配置个人专用机器人的 MS_BOT_TOKEN、正整数 MS_CHAT_ID 和 MS_TELEGRAM_ENABLED=1，再执行 `podman-compose --profile telegram up -d`。机器人会开始接收消息和发送待投递通知。要同时运行多项可选服务，在 .env 中设置 COMPOSE_PROFILES=live,telegram,bark 后运行 `podman-compose up -d`。更改环境变量后应重建对应容器，操作前先检查采集意图和消息队列。

**Bark 三档急警报**。默认关闭。仅需在服务器 `.env` 中设置 `MS_BARK_ENABLED=1`、`MS_BARK_URL=https://api.day.app/你的设备密钥`（可选填写 `MS_BARK_PRICE_LINES` 保命线与 `MS_BARK_TIER2_VOLUME` / `MS_BARK_TIER3_VOLUME`），并在 `COMPOSE_PROFILES` 加入 `bark`，然后执行 `podman-compose --profile bark up -d --build --force-recreate bark`。状态保存在宿主机 `.podman/runtime/bark_state.json`，仅使用只读公开 OKX 行情，不含任何交易密钥。

## 4. 持久化与升级

- 默认将 PostgreSQL 和运行凭证保存在宿主机的 .podman/postgres、.podman/runtime 目录。可通过 MS_DB_MOUNT 和 MS_RUNTIME_MOUNT 指定其他专用目录。运行目录使用 Podman 的 U 选项调整属主，请勿将它指向项目根目录或其他共用目录。
- **从旧版命名卷升级**。先停采集、停止写入并备份数据库和 runtime 卷。旧卷不会自动导入新目录。首次启动前，先用同版本 PostgreSQL 恢复数据库、迁移运行文件并核对权限，或在 .env 中把两个挂载源改为已核实的原卷数据目录。未迁移时新目录会初始化空库。更换项目目录时也要检查相对路径。
- 先在 Web 中停止采集，再执行 `podman-compose --profile live --profile telegram down`。如需禁用外部服务，同时清空 COMPOSE_PROFILES，并将两个开关复原为 0。
- 定期备份数据库、运行目录、.env 和签名资料。原生部署的 backup.sh 依赖宿主机路径。系统重启后还需核对 Podman 自动启动和用户登录保持。
