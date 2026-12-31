# Podman Release 升级约定

每次编写升级命令、脚本或 Release 说明时，保留原部署的 `.env`、`.podman/` 和定制 `compose.yaml`（外部网络 `shared-net`、`container_name: msweb`、Dockge 标签）。不得记录真实凭据或生产域名。使用 `scripts/upgrade_podman.py` 或等效流程，先校验 ZIP，再在临时目录解压并剔除通用 Compose 和私有路径，最后覆盖源码。禁止直接解压到生产目录或自动改写配置。

比较升级起点和目标版本仓库内的 `compose.yaml`，跨版本时覆盖整个区间。仅当新增或修改服务定义时，在升级说明中单列受影响服务和需手动合并的字段，保留现有定制。不要以生产文件和通用模板的差异判断版本变化。
