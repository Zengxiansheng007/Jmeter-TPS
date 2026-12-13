# 单账号试跑

已执行，预期 1 条，实际 1 条。

账号 1 · T01 · 预期 1，实际 1（完整）

账号 1 · T01 · HTTP 200 · 43 ms · 失败 · success=string，登录提示=false

账号 1 · T01 · HTTP 200 · 响应类型 json-object · success=string · 登录提示=false

排查依据：本轮 plan.jmx、分轮 JTL 与本地引擎日志；请求含义请对照原始 cURL。

全账号验证未执行。
