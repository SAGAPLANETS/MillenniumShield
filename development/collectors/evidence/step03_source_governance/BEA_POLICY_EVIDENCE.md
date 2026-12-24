# BEA 来源政策证据矩阵 · 2026-11-16

本轮范围：STEP03_BEA_POLICY_AND_SOURCE_PLAN_OFFLINE_ONLY。证据基线 4991c58dcc61b49f690cfb20f9c410498394efde，冻结解析器 90ae29ecb88e368501a3fe7d2d01ebcd9f7c4e88。[独立审计与授权](https://github.com/SAGAPLANETS/MillenniumShield-Updates/issues/11#issuecomment-6902212587) 是下表政策描述的直接依据。官方 URL 为用户提供的引用目标，本轮未直接访问；无网页快照或条款版本复验，不宣称核验现行条款全文。

| 事项 | 已存证据与边界 | 当前判定／下一道门槛 |
|---|---|---|
| 网站内容使用／转载 | [BEA FAQ 145](https://www.bea.gov/help/faq/145)：据既有审计摘录，BEA 网站材料一般可作为公共领域材料复制，除非另有标示；具体内容仍需核查例外，计划注明来源。 | 支持一般再利用的背景说明；对应材料和最新条款未重新核验。内容再利用不是站点自动化访问许可。 |
| HTML 日历自动访问 | 目标为 `https://www.bea.gov/news/schedule/full`；公开页面可见性和内容再利用 FAQ 都未明确覆盖 GitHub Actions 单次自动请求、私有留存和该路径。此前停机无 BEA HTTP 收据，不代表 BEA 拒绝或禁止。 | `BEA_HTML_PERMISSION_PENDING`；`BLOCKED_POLICY_UNVERIFIED`。需适用于该路径和执行方式的可存档官方政策文本或 BEA 书面确认，再获新的项目限额授权；旧有条件额度不延续。 |
| BEA Data API 程序化统计数据 | [API 文档](https://apps.bea.gov/API/docs/) 与 [API 使用条款](https://apps.bea.gov/api/_pdf/bea_api_tos.pdf)：据既有审计，存在注册、密钥和额度约束的统计数据接口。适用限额与具体使用权限未重新核验。 | `BEA_DATA_API_REQUIRES_SEPARATE_KEY_AND_AUTHORIZATION`。明确数据集/端点、条款、凭据归属与保管、请求和留存规格后分别审批；本轮不创建密钥，不发请求。API 条款不自动覆盖 HTML。 |
| API 是否提供发布日历 | 已有审计、文档链接和摘录未证明存在发布日历端点。统计值、数据期、API 更新时间不能替代计划发布日期或证明官方首次发布时刻。 | `UNVERIFIED`。只有官方文档明确给出日历资源、字段语义及适用条款才考虑该路径；否则保持 HTML 排期与统计序列独立，不用 PCE 实际数据或 FRED 替代。 |

保留下列验收语义：排期 ≠ 实际数据发布时间；请求/收据 UTC、HTTP Date、官方首次发布时间分别保留，未知即 NULL；PIT_VALID=0。real_gets=0；没有 provider GET/HEAD/政策页查询、API 注册、浏览器探测、邮件或 CI。
