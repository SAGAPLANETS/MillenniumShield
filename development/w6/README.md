# 千禧年之盾 · W6 统一只读工作台

Python 3.12 标准库（SQLite 必须支持 deserialize）。从仓库根目录运行：

```bash
python -I -B development/w6/workbench.py
```

浏览器访问 http://127.0.0.1:8766/；状态接口 http://127.0.0.1:8766/api/status。Ctrl+C 退出。默认无证据，显示 NO_DATA。端口冲突时选用 `--port 8767`。拒绝非回环绑定、非本机 Host、未声明路径及写入方法。服务不生成或更新证据。

载入演练：用 `prepare_demo.py` 从经核验的 A6 源码集成 ZIP、S1 本机原 ZIP 和 Issue #4 原始演练 SQLite 提取新目录。无需更改原包。输入允许固定文件名 `w8.sqlite`、`s1.json`、`s1-config.json`、`a6.json` 和 `pins.json`。在该目录新建只读证据副本；真实账号内容、密钥或私人报表不得放入演练目录。目录和文件不得为符号链接。入口接受：

```bash
python -I -B development/w6/prepare_demo.py --out /new/demo --a6 /path/to/source-a6.zip --s1 /path/to/oneclick-s1.zip --w8 /path/to/issue4/vintages.sqlite
python -I -B development/w6/workbench.py --input /new/demo
W6_DEMO=/new/demo W6_HTTP_EVIDENCE=/new/http python -I -B development/w6/tests/test_http.py
```

W8 台账从原字节校验后在内存按冻结 W2/W5-B 哈希格式复核链，不执行模型，亦不把这个检查等同于冻结 Bridge 对模型重算的完整验证。A6 用冻结输出的内部结果哈希并按允许字段投影，未证实历史输入只显示数据等级，不显示账户数值。S1 仅认演练 schema，不采信本地字段所声称的实时运行或手机送达。SHA 与链仅证明局部完整性，不是信任根。过期证据留作回看，不能显示为当前；真实 W8 发行未开放，声称真实模式的输入返回 BLOCKED。三个模块不跨来源拼接。

Windows 后续路线：在实际获准的部署端用 Python 3.12、同一份源码和只读证据目录验证 SQLite deserialize、本机端口、防火墙和启动/退出。不替换正式 W6 启动器，不改变 S1 Windows 原生门禁。当前 Windows 与浏览器原生验收均未完成；已有实际 HTTP 和 HTML 结构证据。
