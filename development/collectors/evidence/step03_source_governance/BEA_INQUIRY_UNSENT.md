# 未发送：BEA 官方咨询草稿

**状态：UNSENT。收件地址／官方联络渠道：UNVERIFIED，未指定。** 此文件只是供 Chat 复审的文字草稿，无发送授权。

**Subject:** Policy clarification: one automated request to BEA's release calendar

Dear Bureau of Economic Analysis team,

We are conducting non-commercial research and would like to validate, once, the published schedule for Personal Income and Outlays. May an isolated GitHub Actions runner make one unauthenticated HTTPS GET to https://www.bea.gov/news/schedule/full under your website access policy?

The request would identify the project and audit issue in a transparent User-Agent. We would make at most one request, cap the response body at 2 MiB, and use no retries, redirects, proxies, or access-control workarounds. If the request were denied or restricted, we would stop. The original response and request receipt would be retained for 30 days in a private audit artifact, with BEA attribution and no redistribution. This is a release-calendar check, not a request for statistical data or repeated collection.

Please confirm whether that procedure is permitted and whether any specific conditions or an official machine-readable release-calendar endpoint apply. If this is not permitted, we will not proceed.

Thank you,  
MillenniumShield project maintainer (draft signature)
